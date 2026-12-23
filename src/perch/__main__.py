"""CLI entry point.

``perch --version`` prints the version and exits. ``perch --check-config``
loads the config (creating defaults on a fresh XDG dir) and exits before
touching Qt — used for packaging self-tests and CI smoke.

Otherwise we configure logging, install the Qt→Python log bridge, construct
the ``QApplication`` in this sync wrapper (qasync 0.28 asserts on
``QApplication.instance() is not None`` before the coroutine runs — see
``docs/01-architecture.md`` §Event loop bootstrap), and drive
:func:`perch.app.main` via ``asyncio.run(..., loop_factory=QEventLoop)``.

With ``--check-config`` a config that does not load is a non-zero exit and
a pinpoint message in both the log file and stderr. A normal start does not
exit on it: :func:`perch.app.main` runs on built-in defaults and opens
Settings with the error (``docs/08-ui.md`` §Validation and error surfacing).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import threading

from . import __version__
from .config import ConfigError, load_or_create
from .logging_setup import configure_logging, install_qt_bridge

log = logging.getLogger(__name__)

# How long teardown may take before the watchdog ends the process. A clean
# shutdown takes well under a second; this only fires on a hang.
SHUTDOWN_GRACE_S = 10.0


def arm_exit_watchdog(seconds: float) -> threading.Timer:
    """Force the process to exit if shutdown has not finished in ``seconds``.

    A Quit or logout sometimes left Perch running after its teardown had
    already saved state and unloaded the KWin script (PERC-0099). The
    timer is a daemon, so a shutdown that finishes is never held up by it.
    """

    def _expire() -> None:
        log.warning("shutdown did not finish in %.0f s; forcing exit", seconds)
        logging.shutdown()
        os._exit(0)

    timer = threading.Timer(seconds, _expire)
    timer.daemon = True
    timer.start()
    return timer


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="perch",
        description="Persistent, compositor-aware window geometry manager.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"perch {__version__}",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable DEBUG logging (equivalent to PERCH_DEBUG=1).",
    )
    parser.add_argument(
        "--check-config",
        action="store_true",
        help=(
            "Load config (creating defaults on a fresh XDG dir) then exit. "
            "Used by packaging self-tests and CI smoke."
        ),
    )
    parser.add_argument(
        "--settings",
        action="store_true",
        help=(
            "Open the settings window: in the running Perch if there is one, "
            "otherwise start Perch and open it. While Perch runs, starting "
            "it again without this does the same."
        ),
    )
    return parser


def cli(argv: list[str] | None = None) -> int:
    """CLI entry point used by ``[project.scripts]``."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.debug:
        os.environ["PERCH_DEBUG"] = "1"

    # stderr only until this copy holds the instance lock (below).
    configure_logging(to_file=False)

    if args.check_config:
        configure_logging()
        try:
            load_or_create()
        except ConfigError as exc:
            log.error("config error: %s", exc)
            print(f"perch: config error: {exc}", file=sys.stderr)
            return 1
        log.info("check-config: ok")
        return 0

    install_qt_bridge()

    # Qt / qasync imports are deferred so --version and --check-config
    # work on systems without PySide6 at import time (doc-only or
    # config-inspection use-cases) and so the offscreen bootstrap can
    # be applied before anything tries to open a display.
    from PySide6.QtWidgets import QApplication
    from qasync import QEventLoop

    from .app import allow_headless_bootstrap
    from .app import main as app_main
    from .i18n import install_translators
    from .ui.sni_probe import is_gnome_wayland, sni_host_available

    allow_headless_bootstrap()

    # qasync >=0.28 requires a QApplication to exist *before* QEventLoop is
    # instantiated (the factory asserts on it). Holding the reference keeps
    # the C++ object alive for the duration of the run.
    app = QApplication.instance() or QApplication(sys.argv)
    # The installed .desktop file: how a desktop finds Perch's name and icon.
    QApplication.setDesktopFileName("io.github.milnet01.Perch")
    # Before the "already running" dialog, so it is translated too.
    install_translators(app)

    from .instance import InstanceChannel, acquire_instance_lock, request_settings

    instance_lock = acquire_instance_lock()
    if instance_lock is None:
        # With or without --settings: where the tray is hidden, starting
        # Perch again from the app menu is the way to its window.
        if request_settings():
            log.info("asked the running Perch to open its settings window")
            return 0
        _report_already_running()
        return 1
    # This copy owns the log file now.
    configure_logging()
    # Lets a later `perch --settings` reach this copy (docs/01 §Startup).
    channel = InstanceChannel()
    if not channel.listen():
        log.warning(
            "could not listen for `perch --settings` requests: %s",
            channel.error_string(),
        )

    # The SNI probe uses sdbus's sync API and must run *before* the
    # asyncio loop starts — sdbus refuses to run sync reads with an
    # asyncio loop attached ("Used sync __get__ method in async
    # environment"). Pass the result into ``main()`` so the async body
    # only sees a pure bool.
    have_host = sni_host_available()
    gnome_wayland = is_gnome_wayland()

    watchdogs: list[threading.Timer] = []
    try:
        return asyncio.run(
            app_main(
                have_sni_host=have_host,
                gnome_wayland=gnome_wayland,
                settings_requests=channel,
                open_settings=args.settings,
                on_shutdown=lambda: watchdogs.append(
                    arm_exit_watchdog(SHUTDOWN_GRACE_S)
                ),
            ),
            loop_factory=QEventLoop,
        )
    finally:
        for timer in watchdogs:
            timer.cancel()
        instance_lock.unlock()


def _report_already_running() -> None:
    """Say why this copy is exiting — on stderr, in the log, and on screen.

    A copy started from the app menu has no terminal, so without the dialog
    the click would appear to do nothing.
    """
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QMessageBox

    message = QCoreApplication.translate(
        "perch.cli",
        "Perch is already running. Look for its icon in the system tray.",
    )
    log.error("another Perch is already running; exiting")
    print(f"perch: {message}", file=sys.stderr)
    if QGuiApplication.platformName() != "offscreen":
        QMessageBox.information(None, "Perch", message)


if __name__ == "__main__":
    sys.exit(cli())
