# -*- coding: utf-8 -*-
#
####################################################
#
# PRISM - Pipeline for animation and VFX projects
#
# www.prism-pipeline.com
#
# contact: contact@prism-pipeline.com
#
####################################################
#
#
# Copyright (C) 2016-2023 Richard Frangenberg
# Copyright (C) 2023 Prism Software GmbH
#
# Licensed under GNU LGPL-3.0-or-later
#
# This file is part of Prism.
#
# Prism is free software: you can redistribute it and/or modify
# it under the terms of the GNU Lesser General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Prism is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Lesser General Public License for more details.
#
# You should have received a copy of the GNU Lesser General Public License
# along with Prism.  If not, see <https://www.gnu.org/licenses/>.


from __future__ import annotations

import os
import sys
import os
import logging
import tempfile
import uuid
from typing import Optional, Any

from qtpy.QtCore import *
from qtpy.QtGui import *
from qtpy.QtWidgets import *

from PrismUtils.Decorators import err_catcher


logger = logging.getLogger(__name__)


def showCaptureError(core: Any, message: str) -> None:
    logger.warning(message)
    if os.getenv("PRISM_SHOW_SCREENSHOT_WARNING", "1") == "1":
        core.popup(message, title="Screen capture failed")


def grabScreenAreaPortal() -> Optional[QPixmap]:
    """Capture through the desktop portal, returning None on user cancellation.

    The desktop manages selection and permissions instead of Prism's overlays.
    Portal images are loaded without deleting files owned by the portal.
    """
    from qtpy.QtDBus import QDBusConnection, QDBusMessage

    bus = QDBusConnection.sessionBus()
    if not bus.isConnected():
        raise RuntimeError("No connection to the session D-Bus.")

    service = "org.freedesktop.portal.Desktop"
    requestInterface = "org.freedesktop.portal.Request"
    token = "prism_screenshot_" + uuid.uuid4().hex
    sender = bus.baseService().lstrip(":").replace(".", "_")
    path = "/org/freedesktop/portal/desktop/request/%s/%s" % (sender, token)
    loop = QEventLoop()
    result = {}

    class Receiver(QObject):
        @Slot("uint", "QVariantMap")
        def response(self, code: int, values: dict) -> None:
            result.update(code=code, values=values)
            loop.quit()

    receiver = Receiver()
    slot = SLOT("response(uint,QVariantMap)")
    if not bus.connect(service, path, requestInterface, "Response", receiver, slot):
        raise RuntimeError("Could not subscribe to the screenshot portal response.")

    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    requestStarted = False
    try:
        message = QDBusMessage.createMethodCall(
            service, "/org/freedesktop/portal/desktop",
            "org.freedesktop.portal.Screenshot", "Screenshot",
        )
        # Qt wraps values in this dictionary as variants automatically.
        message.setArguments(["", {"handle_token": token, "interactive": True}])
        reply = bus.call(message)
        if reply.type() == QDBusMessage.ErrorMessage:
            raise RuntimeError("%s: %s" % (reply.errorName(), reply.errorMessage()))

        arguments = reply.arguments()
        if not arguments or not hasattr(arguments[0], "path"):
            raise RuntimeError("The screenshot portal returned an invalid request handle.")
        requestStarted = True
        returnedPath = arguments[0].path()
        if returnedPath != path:
            bus.disconnect(service, path, requestInterface, "Response", receiver, slot)
            path = returnedPath
            if not bus.connect(service, path, requestInterface, "Response", receiver, slot):
                raise RuntimeError("Could not subscribe to the screenshot portal response.")

        timer.start(120000)
        if not result:
            loop.exec_()
        if not result:
            raise RuntimeError("Timed out waiting for the screenshot portal.")

        if result["code"] == 1:
            return None
        if result["code"] != 0:
            raise RuntimeError("The screenshot portal failed (response %s)." % result["code"])

        uri = result["values"].get("uri")
        if not isinstance(uri, str):
            raise RuntimeError("The screenshot portal did not return an image URI.")
        url = QUrl(uri)
        if not url.isLocalFile() or not url.toLocalFile():
            raise RuntimeError("The screenshot portal did not return a local image URI.")
        pixmap = QPixmap(url.toLocalFile())
        if pixmap.isNull():
            raise RuntimeError("Could not load the screenshot portal image: %s" % url.toLocalFile())
        return pixmap
    finally:
        timer.stop()
        if requestStarted and not result:
            close = QDBusMessage.createMethodCall(service, path, requestInterface, "Close")
            reply = bus.call(close)
            if reply.type() == QDBusMessage.ErrorMessage:
                logger.warning("Could not close screenshot portal request: %s", reply.errorMessage())
        bus.disconnect(service, path, requestInterface, "Response", receiver, slot)


def grabScreenAreaSpectacle() -> Optional[QPixmap]:
    """Capture a KDE region with Spectacle, returning None on cancellation.

    Spectacle must be on PATH. Qt remains responsive during selection, and
    Prism owns and removes the temporary PNG after loading it.
    """
    with tempfile.TemporaryDirectory(prefix="prism_screenshot_") as tempDir:
        filename = os.path.join(tempDir, "preview.png")
        process = QProcess()
        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        process.finished.connect(loop.quit)
        process.errorOccurred.connect(loop.quit)
        try:
            timer.start(120000)
            process.start("spectacle", ["-r", "-b", "-n", "-o", filename])
            if process.state() != QProcess.NotRunning:
                loop.exec_()

            if process.error() != QProcess.UnknownError:
                raise RuntimeError("Spectacle failed: %s" % process.errorString())
            if process.state() != QProcess.NotRunning:
                raise RuntimeError("Timed out waiting for Spectacle.")
            if process.exitStatus() != QProcess.NormalExit or process.exitCode() != 0:
                details = bytes(process.readAllStandardError()).decode("utf-8", errors="replace").strip()
                raise RuntimeError(
                    "Spectacle failed (exit code %s). %s" % (process.exitCode(), details)
                )

            # Cancelling the region selection exits normally without saving.
            if not os.path.exists(filename):
                return None
            pixmap = QPixmap(filename)
            if pixmap.isNull():
                raise RuntimeError("Could not load the Spectacle screenshot.")
            return pixmap
        finally:
            timer.stop()
            if process.state() != QProcess.NotRunning:
                process.kill()
                if not process.waitForFinished(5000):
                    raise RuntimeError("Could not stop the Spectacle screenshot process.")


class ScreenShotOverlay(QWidget):
    """A transparent selection overlay constrained to one physical screen."""

    def __init__(self, screenshot: "ScreenShot", screen: QScreen) -> None:
        super(ScreenShotOverlay, self).__init__(screenshot)
        self.screenshot = screenshot
        self.screen = screen

        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setCursor(Qt.CrossCursor)
        self.setGeometry(screen.geometry())
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.SplashScreen
        )
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

    def mousePressEvent(self, event: Any) -> None:
        self.screenshot.beginSelection(self.mapToGlobal(event.pos()))

    def mouseMoveEvent(self, event: Any) -> None:
        if self.screenshot.origin is not None:
            self.screenshot.updateSelection(self.mapToGlobal(event.pos()))

    def mouseReleaseEvent(self, event: Any) -> None:
        if self.screenshot.origin is not None:
            self.screenshot.captureSelection(self.mapToGlobal(event.pos()))

    def keyPressEvent(self, event: Any) -> None:
        if event.key() == Qt.Key_Escape:
            self.screenshot.close()
        else:
            QWidget.keyPressEvent(self, event)

    def paintEvent(self, event: Any) -> None:
        painter = QPainter(self)
        painter.setBrush(QColor(0, 0, 0, 100))
        painter.setPen(Qt.NoPen)
        painter.drawRect(event.rect())

        if self.screenshot.selection is not None:
            rect = QRect(
                self.mapFromGlobal(self.screenshot.selection.topLeft()),
                self.mapFromGlobal(self.screenshot.selection.bottomRight()),
            ).normalized()
            painter.setCompositionMode(QPainter.CompositionMode_Clear)
            painter.drawRect(rect)
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
            painter.setPen(QPen(QColor(200, 150, 0, 255), 1))
            painter.drawRect(rect)


class ScreenShot(QDialog):
    """Provides screen capture functionality for Prism.
    
    This class creates one transparent overlay window per screen, allowing
    users to select a rectangular area without mixed-DPI geometry errors.
    Used for capturing project previews, asset thumbnails, and screenshots.
    
    Attributes:
        core: PrismCore instance
        imgmap: Captured image pixmap
        origin (QPoint): Global start point of the selection rectangle
        selection (QRect): Global selection rectangle
        overlays (list[ScreenShotOverlay]): Per-screen overlay windows
    """

    def __init__(self, core: Any, parent: Optional[QWidget] = None) -> None:
        """Initialize ScreenShot capture dialog.
        
        Args:
            core: PrismCore instance
            parent: Owning dialog, defaulting to the active modal widget
        """
        if parent is None:
            parent = QApplication.activeModalWidget()
        super(ScreenShot, self).__init__(parent)
        self.core = core

        self.imgmap = None
        self.origin = None

        self.selection = None
        self.eventLoop = None
        self.overlays = [
            ScreenShotOverlay(self, screen) for screen in QApplication.screens()
        ]

    @err_catcher(name=__name__)
    def beginSelection(self, position: QPoint) -> None:
        self.origin = position
        self.selection = QRect(position, QSize())

    @err_catcher(name=__name__)
    def updateSelection(self, position: QPoint) -> None:
        self.selection = QRect(self.origin, position).normalized()
        for overlay in self.overlays:
            overlay.update()

    @err_catcher(name=__name__)
    def captureSelection(self, position: QPoint) -> None:
        """Capture the selection, rejecting failed or partial screen captures."""
        self.updateSelection(position)
        if self.selection is not None:
            for overlay in self.overlays:
                overlay.hide()

            selection = self.selection
            self.imgmap = QPixmap(selection.size())
            self.imgmap.fill(Qt.transparent)

            painter = QPainter()
            captureSucceeded = False
            try:
                if not self.imgmap.isNull() and painter.begin(self.imgmap):
                    capturedScreen = False
                    for screen in QApplication.screens():
                        screen_rect = screen.geometry()
                        capture_rect = selection.intersected(screen_rect)
                        if capture_rect.isEmpty():
                            continue

                        pixmap = screen.grabWindow(
                            0,
                            capture_rect.x() - screen_rect.x(),
                            capture_rect.y() - screen_rect.y(),
                            capture_rect.width(),
                            capture_rect.height(),
                        )
                        if pixmap.isNull():
                            break

                        painter.drawPixmap(capture_rect.topLeft() - selection.topLeft(), pixmap)
                        capturedScreen = True
                    else:
                        captureSucceeded = capturedScreen
            finally:
                if painter.isActive():
                    painter.end()
                if not captureSucceeded:
                    self.imgmap = None
                self.close()

            if not captureSucceeded:
                msg = "Unable to capture the selected screen area."
                if sys.platform.startswith("linux"):
                    msg += (
                        "\n\nWayland or XWayland may restrict desktop capture."
                        "\nUse your desktop's screenshot tool, then import or paste "
                        "the image into Prism."
                        "\nIf available, you can also try Prism in an X11/Xorg session."
                    )
                showCaptureError(self.core, msg)

    def exec_(self) -> int:
        self.eventLoop = QEventLoop()
        for overlay in self.overlays:
            overlay.show()
        if self.overlays:
            focusedOverlay = next(
                (overlay for overlay in self.overlays if overlay.geometry().contains(QCursor.pos())),
                self.overlays[0],
            )
            focusedOverlay.activateWindow()
            focusedOverlay.setFocus()
        return self.eventLoop.exec_()

    def close(self) -> bool:
        for overlay in self.overlays:
            overlay.close()
        if self.eventLoop is not None:
            self.eventLoop.quit()
        return super(ScreenShot, self).close()


def grabScreenArea(core: Any, parent: Optional[QWidget] = None) -> Optional[QPixmap]:
    """Show screenshot tool to capture screen area.

    GNOME Wayland sessions use the desktop portal's selection and consent UI,
    including when Qt is running through XWayland. KDE Linux sessions use
    Spectacle's region selection. Other sessions use overlays.
    
    Args:
        core: Prism core instance
        parent: Owning dialog, defaulting to the active modal widget
        
    Returns:
        Captured screen area as QPixmap or None if canceled or capture failed
    """
    desktop = os.getenv("XDG_CURRENT_DESKTOP", "").upper().split(":")
    wayland = (
        os.getenv("XDG_SESSION_TYPE", "").lower() == "wayland"
        or QApplication.platformName().lower().startswith("wayland")
    )
    if sys.platform.startswith("linux") and "KDE" in desktop:
        try:
            return grabScreenAreaSpectacle()
        except (OSError, RuntimeError) as e:
            showCaptureError(
                core,
                "Unable to capture the screen using Spectacle."
                "\n\n%s\n\nCheck that Spectacle is installed and available on PATH. "
                "You can also use your desktop's screenshot tool and import or paste "
                "the image into Prism." % e,
            )
            return None

    if sys.platform.startswith("linux") and wayland and "GNOME" in desktop:
        try:
            return grabScreenAreaPortal()
        except (ImportError, RuntimeError) as e:
            showCaptureError(
                core,
                "Unable to capture the screen using the desktop screenshot portal."
                "\n\n%s\n\nCheck that xdg-desktop-portal and its GNOME backend are available. "
                "You can also use your desktop's screenshot tool and import or paste "
                "the image into Prism." % e,
            )
            return None

    ss = ScreenShot(core, parent=parent)
    try:
        ss.exec_()
        return ss.imgmap
    finally:
        ss.deleteLater()