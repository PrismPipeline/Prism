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


import os
import sys
import platform
import logging
from datetime import datetime
from typing import Any, Callable, Optional, List, Dict, Tuple

prismRoot = os.path.abspath(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

if __name__ == "__main__":
    sys.path.append(os.path.join(prismRoot, "Scripts"))
    import PrismCore

from qtpy.QtCore import *
from qtpy.QtGui import *
from qtpy.QtWidgets import *

uiPath = os.path.join(os.path.dirname(__file__), "UserInterfaces")
if uiPath not in sys.path:
    sys.path.append(uiPath)

prjScriptPath = os.path.join(os.path.dirname(__file__))
if prjScriptPath not in sys.path:
    sys.path.append(prjScriptPath)

if eval(os.getenv("PRISM_DEBUG", "False")):
    for module in [
        "ProjectBrowser_ui",
        "SceneBrowser",
        "ProductBrowser",
        "MediaBrowser",
    ]:
        try:
            del sys.modules[module]
        except:
            pass

import SceneBrowser
import ProductBrowser
import MediaBrowser

from PrismUtils.Decorators import err_catcher
from UserInterfaces import ProjectBrowser_ui


logger = logging.getLogger(__name__)


class ProjectBrowser(QMainWindow, ProjectBrowser_ui.Ui_mw_ProjectBrowser):
    """Main Project Browser window for navigating project assets and outputs.
    
    Central hub for accessing scenefiles, products, and media across the project.
    Integrates multiple browser tabs (Scene, Product, Media) with project-wide
    settings and location management.
    
    Attributes:
        showing (Signal): Emitted when browser window is shown, passes self.
        core: Reference to Prism core instance.
        tabs (List): List of browser tab widgets.
        previousTab (Optional[int]): Index of previously active tab.
        locations (List[Dict]): Available storage locations (global, local, etc.).
        closeParm (str): Config key for close-after-load setting.
        sceneBrowser: SceneBrowser tab widget.
        productBrowser: ProductBrowser tab widget.
        mediaBrowser: MediaBrowser tab widget.
        act_filesizes: Action for showing file sizes.
        act_rememberTab: Action for remembering active tab.
        act_rememberWidgetSizes: Action for remembering widget sizes.
        act_clearConfigCache: Action for clearing config cache on refresh.
    """
    showing = Signal(object)
    tabCreated = Signal(object)

    def __init__(self, core: Any) -> None:
        """Initialize the Project Browser window.
        
        Args:
            core: Prism core instance.
        """
        startTime = datetime.now()
        QMainWindow.__init__(self)
        self.setupUi(self)
        self.core = core

        logger.debug("Initializing Project Browser")

        self.core.parentWindow(self)

        title = "Prism %s - %s - %s" % (self.core.version, self.core.tr("Project Browser"), self.core.projectName)
        if self.core.status in ["starting", "waitingForDelayedPlugins"]:
            if self.core.status != "starting" or self.core.plugins._delayedPluginPaths or self.core.plugins._delayedLoader:
                title += " (loading plugins...)"
                self.core.registerCallback("onPluginsLoaded", self.onPluginsLoaded)

        self.setWindowTitle(title)
        self.tabs = []
        self.lazyTabFactories = {}
        self.previousTab = None
        self.locations = [{"name": "global"}]
        if self.core.useLocalFiles:
            self.locations.append({"name": "local"})

        self.closeParm = "closeafterload"
        self.loadLayout()
        self.connectEvents()
        self.core.callback(name="onProjectBrowserStartup", args=[self])
        endTime = datetime.now()
        logger.debug("Project Browser startup duration: %s" % (endTime - startTime))

    @err_catcher(name=__name__)
    def connectEvents(self) -> None:
        """Connect UI signals to handler methods.
        
        Sets up connections for menu actions, tab changes, and toolbar buttons.
        """
        self.actionPrismSettings.triggered.connect(self.core.prismSettings)
        self.actionStateManager.triggered.connect(self.core.stateManager)
        self.actionOpenOnStart.toggled.connect(self.triggerOpen)
        self.actionCheckForUpdates.toggled.connect(self.triggerUpdates)
        self.actionCheckForShotFrameRange.toggled.connect(self.triggerFrameranges)
        self.actionCloseAfterLoad.toggled.connect(self.triggerCloseLoad)
        self.actionAutoplay.toggled.connect(self.triggerAutoplay)

        self.act_filesizes.toggled.connect(self.triggerShowFileSizes)
        self.act_rememberTab.toggled.connect(self.triggerRememberTab)
        self.act_rememberWidgetSizes.toggled.connect(self.triggerRememberWidgetSizes)
        self.act_clearConfigCache.toggled.connect(self.triggerClearConfigCacheOnRefresh)
        self.tbw_project.currentChanged.connect(self.tabChanged)

    def enterEvent(self, event: Any) -> None:
        """Handle mouse enter event.
        
        Restores normal cursor state.
        
        Args:
            event: Enter event.
        """
        try:
            QApplication.restoreOverrideCursor()
        except:
            pass

    def showEvent(self, event: Any) -> None:
        """Handle show event.
        
        Emits showing signal and calls onProjectBrowserShow callback.
        Rechecks screen bounds after callbacks and native window placement.
        
        Args:
            event: Show event.
        """
        self.fitWindowToScreen()
        self.showing.emit(self)
        self.core.callback(name="onProjectBrowserShow", args=[self])
        QTimer.singleShot(0, self.fitWindowToScreen)

    def resizeEvent(self, event: Any) -> None:
        """Handle resize event.
        
        Args:
            event: Resize event.
        """
        self.closeMenus()

    def moveEvent(self, event: Any) -> None:
        """Handle move event.
        
        Args:
            event: Move event.
        """
        self.closeMenus()

    @err_catcher(name=__name__)
    def closeMenus(self) -> None:
        """Close any open popup menus.
        """
        if hasattr(self, "w_user") and self.w_user.isVisible():
            self.w_user.close()

        if hasattr(self, "w_projects") and self.w_projects.isVisible():
            self.w_projects.close()

    @err_catcher(name=__name__)
    def keyPressEvent(self, e: Any) -> None:
        """Handle keyboard events.
        
        Args:
            e: Key press event.
        """
        if e.key() == Qt.Key_F5:
            self.refreshUiTriggered()

    @err_catcher(name=__name__)
    def onPluginsLoaded(self):
        """Handle plugins loaded event."""
        self.setWindowTitle(self.windowTitle().replace(" (loading plugins...)", ""))

    @err_catcher(name=__name__)
    def loadLayout(self) -> None:
        """Load and configure the window layout.
        
        Sets up menus, toolbars, browser tabs, and loads saved settings.
        """
        self.setCentralWidget(self.scrollArea)
        self.helpMenu = QMenu(self.core.tr("Help"), self)

        self.actionWebsite = QAction(self.core.tr("Visit website"), self)
        self.actionWebsite.triggered.connect(lambda: self.core.openWebsite("home"))
        path = os.path.join(self.core.prismRoot, "Scripts", "UserInterfacesPrism", "open-web.png")
        icon = self.core.media.getColoredIcon(path)
        self.actionWebsite.setIcon(icon)
        self.helpMenu.addAction(self.actionWebsite)

        self.actionDiscord = QAction(self.core.tr("Discord"), self)
        self.actionDiscord.triggered.connect(lambda: self.core.openWebsite("discord"))
        path = os.path.join(self.core.prismRoot, "Scripts", "UserInterfacesPrism", "discord.png")
        icon = self.core.media.getColoredIcon(path)
        self.actionDiscord.setIcon(icon)
        self.helpMenu.addAction(self.actionDiscord)

        self.actionWebsite = QAction(self.core.tr("Tutorials"), self)
        self.actionWebsite.triggered.connect(lambda: self.core.openWebsite("tutorials"))
        path = os.path.join(self.core.prismRoot, "Scripts", "UserInterfacesPrism", "tutorials.png")
        icon = self.core.media.getColoredIcon(path)
        self.actionWebsite.setIcon(icon)
        self.helpMenu.addAction(self.actionWebsite)

        self.actionWebsite = QAction(self.core.tr("Documentation"), self)
        self.actionWebsite.triggered.connect(
            lambda: self.core.openWebsite("documentation")
        )
        path = os.path.join(self.core.prismRoot, "Scripts", "UserInterfacesPrism", "book.png")
        icon = self.core.media.getColoredIcon(path)
        self.actionWebsite.setIcon(icon)
        self.helpMenu.addAction(self.actionWebsite)

        self.actionAbout = QAction(self.core.tr("About..."), self)
        self.actionAbout.triggered.connect(lambda x=None: self.core.showAbout())
        path = os.path.join(self.core.prismRoot, "Scripts", "UserInterfacesPrism", "info.png")
        icon = self.core.media.getColoredIcon(path)
        self.actionAbout.setIcon(icon)
        self.helpMenu.addAction(self.actionAbout)

        self.menubar.addMenu(self.helpMenu)

        self.act_filesizes = QAction("Show filesizes", self)
        self.act_filesizes.setCheckable(True)
        self.act_filesizes.setChecked(False)
        self.menuTools.insertAction(self.actionAutoplay, self.act_filesizes)

        self.act_rememberTab = QAction("Remember active tab", self)
        self.act_rememberTab.setCheckable(True)
        self.act_rememberTab.setChecked(True)
        self.menuTools.insertAction(self.actionAutoplay, self.act_rememberTab)

        self.act_rememberWidgetSizes = QAction("Remember widget sizes", self)
        self.act_rememberWidgetSizes.setCheckable(True)
        self.act_rememberWidgetSizes.setChecked(False)
        self.menuTools.insertAction(self.actionAutoplay, self.act_rememberWidgetSizes)

        self.act_clearConfigCache = QAction("Clear config cache on refresh", self)
        self.act_clearConfigCache.setCheckable(True)
        self.act_clearConfigCache.setChecked(True)
        self.menuTools.insertAction(self.actionAutoplay, self.act_clearConfigCache)

        path = os.path.join(self.core.prismRoot, "Scripts", "UserInterfacesPrism", "configure.png")
        icon = self.core.media.getColoredIcon(path)
        self.actionPrismSettings.setIcon(icon)
        self.actionPrismSettings.setMenuRole(QAction.NoRole)  # to keep the action in it's menu on MacOS

        self.act_console = QAction("Console...", self)
        self.act_console.triggered.connect(lambda: self.core.openConsole(self))
        path = os.path.join(self.core.prismRoot, "Scripts", "UserInterfacesPrism", "console.png")
        icon = self.core.media.getColoredIcon(path)
        self.act_console.setIcon(icon)
        self.menuTools.addAction(self.act_console)
        self.act_console.setVisible(self.core.debugMode)

        self.recentMenu = QMenu("Recent", self)
        path = os.path.join(self.core.prismRoot, "Scripts", "UserInterfacesPrism", "history.png")
        icon = self.core.media.getColoredIcon(path)
        self.recentMenu.setIcon(icon)
        try:
            self.recentMenu.setToolTipsVisible(True)
        except:
            pass

        self.menuTools.addMenu(self.recentMenu)
        self.refreshRecentMenu()

        self.actionSendFeedback = QAction(self.core.tr("Send feedback..."), self)
        self.actionSendFeedback.triggered.connect(self.core.sendFeedbackDlg)
        self.menubar.addAction(self.actionSendFeedback)
        self.w_menuCorner = QWidget()
        self.lo_corner = QHBoxLayout()
        self.w_menuCorner.setLayout(self.lo_corner)

        path = os.path.join(self.core.prismRoot, "Scripts", "UserInterfacesPrism", "user.png")
        icon = self.core.media.getColoredIcon(path)
        self.b_user = QToolButton()
        self.b_user.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.b_user.setIcon(icon)
        self.b_user.clicked.connect(self.onUserClicked)
        self.b_user.setFocusPolicy(Qt.StrongFocus)
        self.b_user.setToolTip("Current User")
        if self.core.appPlugin.pluginName != "Standalone":
            self.b_user.setStyleSheet("""
                QPushButton, QToolButton {
                    background: transparent;
                    border: 0px solid transparent;
                }
                QPushButton:hover, QToolButton:hover,
                QPushButton:focus, QToolButton:focus {
                    background-color: rgba(250, 250, 250, 40);
                }
                QPushButton:pressed, QToolButton:pressed {
                    background-color: rgba(250, 250, 250, 60);
                }
            """)

        path = os.path.join(self.core.prismRoot, "Scripts", "UserInterfacesPrism", "project.png")
        icon = self.core.media.getColoredIcon(path)
        self.b_projects = QToolButton(self.w_menuCorner)
        self.b_projects.setText(self.core.projectName)
        self.b_projects.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.b_projects.setIcon(icon)
        self.b_projects.clicked.connect(self.onProjectsClicked)
        self.b_projects.setFocusPolicy(Qt.StrongFocus)
        self.b_projects.setToolTip("Current Project")
        if self.core.appPlugin.pluginName != "Standalone":
            self.b_projects.setStyleSheet("""
                QPushButton, QToolButton {
                    background: transparent;
                    border: 0px solid transparent;
                }
                QPushButton:hover, QToolButton:hover,
                QPushButton:focus, QToolButton:focus {
                    background-color: rgba(250, 250, 250, 40);
                }
                QPushButton:pressed, QToolButton:pressed {
                    background-color: rgba(250, 250, 250, 60);
                }
            """)

        self.b_refreshTabs = QToolButton()
        self.lo_corner.addWidget(self.b_user)
        self.lo_corner.addWidget(self.b_projects)
        self.lo_corner.addWidget(self.b_refreshTabs)
        
        self.lo_corner.setContentsMargins(0, 0, 10, 0)
        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "refresh.png"
        )
        icon = self.core.media.getColoredIcon(path)
        self.b_refreshTabs.setIcon(icon)
        self.b_refreshTabs.clicked.connect(self.refreshUiTriggered)
        self.b_refreshTabs.setIconSize(QSize(20, 20))
        self.b_refreshTabs.setToolTip("Refresh")
        if self.core.appPlugin.pluginName != "Standalone":
            self.b_refreshTabs.setStyleSheet("""
                QPushButton, QToolButton {
                    background: transparent;
                    border: 0px solid transparent;
                }
                QPushButton:hover, QToolButton:hover,
                QPushButton:focus, QToolButton:focus {
                    background-color: rgba(250, 250, 250, 40);
                }
                QPushButton:pressed, QToolButton:pressed {
                    background-color: rgba(250, 250, 250, 60);
                }
            """)

        self.b_refreshTabs.setContextMenuPolicy(Qt.CustomContextMenu)
        self.b_refreshTabs.customContextMenuRequested.connect(
            lambda x: self.showContextMenu("refresh")
        )

        if platform.system() == "Darwin":
            parentWidget = self.tbw_project
        else:
            parentWidget = self.menubar

        parentWidget.setCornerWidget(self.w_menuCorner)

        cData = self.core.getConfig()
        glbData = cData.get("globals", {})
        brsData = cData.get("browser", {})

        if "showonstartup" in glbData:
            self.actionOpenOnStart.setChecked(glbData["showonstartup"])

        if "check_import_versions" in glbData:
            self.actionCheckForUpdates.setChecked(glbData["check_import_versions"])

        if "checkframeranges" in glbData:
            self.actionCheckForShotFrameRange.setChecked(glbData["checkframeranges"])

        if self.closeParm in brsData:
            self.actionCloseAfterLoad.setChecked(brsData[self.closeParm])

        if "autoplaypreview" in brsData:
            state = brsData["autoplaypreview"]
            self.actionAutoplay.setChecked(state)

        if "showFileSizes" in glbData:
            self.act_filesizes.setChecked(glbData["showFileSizes"])

        if "rememberTab" in glbData:
            self.act_rememberTab.setChecked(glbData["rememberTab"])

        if "rememberWidgetSizes" in brsData:
            self.act_rememberWidgetSizes.setChecked(brsData["rememberWidgetSizes"])

        if "clearConfigCacheOnRefresh" in brsData:
            self.act_clearConfigCache.setChecked(brsData["clearConfigCacheOnRefresh"])

        self.addTab(
            self.core.tr("Scenefiles"),
            createWidget=self.createSceneBrowser,
        )
        self.addTab(
            self.core.tr("Products"),
            createWidget=self.createProductBrowser,
        )
        self.addTab(
            self.core.tr("Media"),
            createWidget=self.createMediaBrowser,
        )

        self.tbw_project.setStyleSheet("QTabWidget::tab-bar {alignment: center;}")

        self.core.callback(name="projectBrowser_loadUI", args=[self])
        if brsData.get("selectedContext", None):
            navData = brsData["selectedContext"]
        else:
            navData = None

        if self.act_rememberTab.isChecked() and brsData.get("currentProjectTab", None):
            for idx in range(self.tbw_project.count()):
                if (
                    self.tbw_project.widget(idx).property("tabType")
                    == brsData["currentProjectTab"]
                ):
                    self.showTab(brsData["currentProjectTab"])
                    self.tabChanged(idx, navData)
                    break
            else:
                self.tabChanged(0, navData)
        else:
            self.tabChanged(0, navData)

        if self.tbw_project.count() == 0:
            self.tbw_project.setVisible(False)

        self.restoreWindowSize(brsData)
        self.updateTabSize(self.tbw_project.currentIndex())

        self.scrollArea.setStyleSheet("QScrollArea { border-width: 0px;}")
        self.lo_scrollArea.setContentsMargins(0, 9, 0, 0)
        self.refreshUser()

    #         ssheet = """
    # QWidget#header {
    #     background-image: url("D:/test.png");
    #     background-repeat: no-repeat;
    # }
    # """
    #         self.centralwidget.setObjectName("header")
    #         self.centralwidget.setStyleSheet(ssheet)

    @err_catcher(name=__name__)
    def restoreWindowSize(self, browserData: Dict[str, Any]) -> None:
        """Restore the shared size, converting 96-DPI units to host coordinates."""
        windowSize = browserData.get("windowSize")
        if windowSize:
            width, height = windowSize
            if browserData.get("windowSizeFormat") == "dpi96":
                width *= self.logicalDpiX() / 96.0
                height *= self.logicalDpiY() / 96.0

            self.resize(round(width), round(height))

        self.fitWindowToScreen()

    @err_catcher(name=__name__)
    def fitWindowToScreen(self) -> None:
        """Keep the window frame 100 pixels inside the screen's work area."""
        if self.isMaximized() or self.isFullScreen():
            return

        screen = self.screen() or QApplication.primaryScreen()
        if not screen:
            return

        available = screen.availableGeometry().adjusted(100, 100, -100, -100)
        frame = self.frameGeometry()
        frameWidth = max(0, frame.width() - self.width())
        frameHeight = max(0, frame.height() - self.height())
        width = min(self.width(), max(1, available.width() - frameWidth))
        height = min(self.height(), max(1, available.height() - frameHeight))
        self.resize(width, height)

        frame = self.frameGeometry()
        x = max(available.left(), min(frame.left(), available.right() - frame.width() + 1))
        y = max(available.top(), min(frame.top(), available.bottom() - frame.height() + 1))
        if x != frame.left() or y != frame.top():
            self.move(x, y)

    @err_catcher(name=__name__)
    def refreshRecentMenu(self) -> None:
        """Refresh the recent scenefiles menu.
        
        Populates menu with recently accessed scenefiles.
        """
        if not self.core.isObjectValid(self) or not self.core.isObjectValid(self.recentMenu):
            return

        self.recentMenu.clear()
        recents = self.core.getRecentScenefiles()
        for recent in recents:
            recentName = os.path.basename(recent)
            entity = self.core.getScenefileData(recent)
            entityName = self.core.entities.getEntityName(entity)
            if entityName:
                recentName = "%s - %s" % (entityName, recentName)

            act = QAction(recentName, self)
            act.setToolTip(recent)
            act.triggered.connect(lambda x=None, r=recent: self.onRecentClicked(r))
            icon = self.core.getIconForFileType(os.path.splitext(recent)[1])
            if icon:
                act.setIcon(icon)
            self.recentMenu.addAction(act)

        self.recentMenu.setEnabled(not self.recentMenu.isEmpty())

    @err_catcher(name=__name__)
    def onRecentClicked(self, recent: str) -> None:
        """Handle recent scenefile menu item click.
        
        Args:
            recent: Path to recent scenefile.
        """
        if not hasattr(self, "sceneBrowser"):
            self.createSceneBrowser()

        mods = QApplication.keyboardModifiers()
        if mods == Qt.ControlModifier:
            self.showTab("Scenefiles")
            data = self.core.getScenefileData(recent)
            self.sceneBrowser.navigate(data)
        else:
            self.sceneBrowser.exeFile(recent)

    @err_catcher(name=__name__)
    def refreshUser(self) -> None:
        """Refresh the username display in the menu bar.
        """
        self.b_user.setText(self.core.username)
        self.menubar.adjustSize()
        self.b_projects.adjustSize()

    @err_catcher(name=__name__)
    def addTab(
        self,
        name: str,
        widget: Optional[Any] = None,
        position: int = -1,
        createWidget: Optional[Callable[[], Any]] = None,
    ) -> None:
        """Add a browser tab.
        
        Args:
            name: Tab display name.
            widget: Widget to display in tab. Required unless createWidget is set.
            position: Tab position index, -1 for append.
            createWidget: Optional factory which creates the widget on first use.
        """
        if widget is None and createWidget is None:
            raise ValueError("Either widget or createWidget must be provided.")

        if widget is None:
            widget = QWidget()
            self.lazyTabFactories[widget] = createWidget

        widget.setProperty("tabType", name)
        widget.setAutoFillBackground(False)
        self.tbw_project.insertTab(position, widget, name)
        self.tabs.append(widget)
        curIdx = self.tbw_project.currentIndex()
        if curIdx != position and (position != -1 or curIdx != (self.tbw_project.count() - 1)):
            widget.hide()

    @err_catcher(name=__name__)
    def createTabWidget(self, tab: int) -> Optional[Any]:
        """Create and install a lazily registered tab widget."""
        placeholder = self.tbw_project.widget(tab)
        factory = self.lazyTabFactories.pop(placeholder, None)
        if not factory:
            return placeholder

        name = self.tbw_project.tabText(tab)
        icon = self.tbw_project.tabIcon(tab)
        tooltip = self.tbw_project.tabToolTip(tab)
        widget = factory()
        if not isinstance(widget, QWidget):
            raise TypeError("A tab factory must return a QWidget.")

        widget.setProperty("tabType", placeholder.property("tabType"))
        widget.setAutoFillBackground(False)
        signalsBlocked = self.tbw_project.blockSignals(True)
        self.tbw_project.removeTab(tab)
        self.tbw_project.insertTab(tab, widget, name)
        self.tbw_project.setTabIcon(tab, icon)
        self.tbw_project.setTabToolTip(tab, tooltip)
        self.tbw_project.setCurrentIndex(tab)
        self.tbw_project.blockSignals(signalsBlocked)

        self.tabs[self.tabs.index(placeholder)] = widget
        placeholder.deleteLater()
        self.tabCreated.emit(widget)
        return widget

    @err_catcher(name=__name__)
    def createSceneBrowser(self) -> Any:
        """Create the Scene Browser tab on demand."""
        self.sceneBrowser = SceneBrowser.SceneBrowser(
            core=self.core, projectBrowser=self, refresh=False
        )
        return self.sceneBrowser

    @err_catcher(name=__name__)
    def createProductBrowser(self) -> Any:
        """Create the Product Browser tab on demand."""
        self.productBrowser = ProductBrowser.ProductBrowser(
            core=self.core, refresh=False, projectBrowser=self
        )
        self.productBrowser.autoClose = False
        return self.productBrowser

    @err_catcher(name=__name__)
    def createMediaBrowser(self) -> Any:
        """Create the Media Browser tab on demand."""
        self.mediaBrowser = MediaBrowser.MediaBrowser(
            core=self.core, projectBrowser=self, refresh=False
        )
        return self.mediaBrowser

    @err_catcher(name=__name__)
    def closeEvent(self, event: Any) -> None:
        """Handle window close event.
        
        Saves settings and cleans up resources.
        
        Args:
            event: Close event.
        """
        visible = []
        for i in range(self.tbw_project.count()):
            visible.append(self.tbw_project.widget(i).property("tabType"))

        cData = []

        curW = self.tbw_project.widget(self.tbw_project.currentIndex())
        if curW:
            currentType = curW.property("tabType")
            selContext = curW.getSelectedContext() if curW and hasattr(curW, "getSelectedContext") else None
        else:
            currentType = ""
            selContext = None

        cData = {
            "browser": {
                "currentProjectTab": currentType,
                "windowSize": [
                    self.width() * 96.0 / self.logicalDpiX(),
                    self.height() * 96.0 / self.logicalDpiY(),
                ],
                "windowSizeFormat": "dpi96",
                "selectedContext": selContext
            }
        }

        for pluginName in getattr(self, "appFilters", []):
            cData["browser"]["sceneFilter"][pluginName] = self.appFilters[pluginName][
                "show"
            ]

        for tab in self.tabs:
            if hasattr(tab, "saveSettings"):
                tab.saveSettings(cData)

        self.core.setConfig(data=cData, updateNestedData={"exclude": ["selectedContext"]})

        if hasattr(self, "mediaBrowser"):
            pb = self.mediaBrowser.w_preview.mediaPlayer
            if pb and pb.timeline and pb.timeline.state() != QTimeLine.NotRunning:
                pb.timeline.setPaused(True)

        QPixmapCache.clear()
        if hasattr(self, "sceneBrowser"):
            if hasattr(self.sceneBrowser, "detailWin") and self.sceneBrowser.detailWin.isVisible():
                self.sceneBrowser.detailWin.close()

        self.core.callback(name="onProjectBrowserClose", args=[self])

        event.accept()

    @err_catcher(name=__name__)
    def onUserClicked(self, state: Optional[bool] = None) -> None:
        """Handle user button click.
        
        Shows/hides user selection widget.
        
        Args:
            state: Button state (unused).
        """
        if hasattr(self, "w_user") and self.w_user.isVisible():
            self.w_user.close()
            return

        if not hasattr(self, "w_user"):
            self.w_user = UserWidget(self)
            self.b_user.setFocusProxy(self.w_user)

        self.w_user.showWidget()
        pos = self.b_user.mapToGlobal(self.b_user.geometry().bottomRight())
        y = self.menubar.mapToGlobal(self.menubar.geometry().bottomRight()).y()
        newPos = QPoint((pos-QPoint(self.w_user.geometry().width(), 0)).x(), y)
        self.w_user.move(newPos)

    @err_catcher(name=__name__)
    def onProjectsClicked(self, state: Optional[bool] = None) -> None:
        """Handle projects button click.
        
        Shows/hides project selection widget.
        
        Args:
            state: Button state (unused).
        """
        if hasattr(self, "w_projects") and self.w_projects.isVisible():
            self.w_projects.close()
            return

        if not hasattr(self, "w_projects"):
            self.w_projects = self.core.projects.ProjectListWidget(self)
            self.b_projects.setFocusProxy(self.w_projects)
            self.w_projects.signalSizeChanged.connect(self.positionProjectsWidget)

        self.w_projects.setMinimumWidth(510)
        self.w_projects.setMinimumHeight(self.w_projects.preferredHeight)
        self.w_projects.resize(510, self.w_projects.preferredHeight)
        self.w_projects.showWidget()
        self.positionProjectsWidget()

    @err_catcher(name=__name__)
    def positionProjectsWidget(self) -> None:
        """Keep the project picker aligned to its button on the current screen."""
        anchor = self.b_projects.mapToGlobal(QPoint(self.b_projects.width(), self.b_projects.height()))
        screen = QApplication.screenAt(anchor) or self.screen()
        available = screen.availableGeometry()
        self.w_projects.setMinimumWidth(min(510, available.width()))
        self.w_projects.setMinimumHeight(min(self.w_projects.preferredHeight, available.height()))
        width = min(self.w_projects.width(), available.width())
        height = min(self.w_projects.height(), available.height())
        self.w_projects.resize(width, height)
        x = max(available.left(), min(anchor.x() - width, available.right() - width + 1))
        y = anchor.y()
        if y + height > available.bottom() + 1:
            y = self.b_projects.mapToGlobal(QPoint(0, 0)).y() - height

        y = max(available.top(), min(y, available.bottom() - height + 1))
        self.w_projects.move(QPoint(x, y))

    @err_catcher(name=__name__)
    def tabChanged(self, tab: int, navData: Optional[Dict[str, Any]] = None) -> None:
        """Handle tab change event.
        
        Args:
            tab: New tab index.
            navData: Optional navigation data to pass to new tab.
        """
        if self.previousTab is not None:
            prev = self.tbw_project.widget(self.previousTab)
        else:
            prev = None

        curW = self.createTabWidget(tab)
        if curW and hasattr(curW, "entered"):
            curW.entered(prevTab=prev, navData=navData)

        if getattr(curW, "refreshStatus", "valid") == "invalid":
            curW.refreshUI()

        self.updateTabSize(tab)
        self.previousTab = tab

    @err_catcher(name=__name__)
    def triggerAutoplay(self, checked: bool = False) -> None:
        """Apply the autoplay setting once the Media Browser exists."""
        if hasattr(self, "mediaBrowser"):
            self.mediaBrowser.triggerAutoplay(checked)

    @err_catcher(name=__name__)
    def updateTabSize(self, tab: int) -> None:
        """Update tab widget size policies.
        
        Args:
            tab: Tab index to make active.
        """
        for idx in range(self.tbw_project.count()):
            if idx != tab:
                self.tbw_project.widget(idx).setSizePolicy(
                    QSizePolicy.Ignored, QSizePolicy.Ignored
                )

        curWidget = self.tbw_project.widget(tab)
        if not curWidget:
            return

        curWidget.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)

    @err_catcher(name=__name__)
    def checkVisibleTabs(self) -> bool:
        """Check if any tabs are visible.
        
        Returns:
            True if tabs exist, False if browser failed to load.
        """
        cw = self.tbw_project.currentWidget()
        if not cw:
            self.core.popup(
                "The Project Browser couldn't load correctly. Please restart Prism and contact the support in case of any errors."
            )
            return False

        return True

    @err_catcher(name=__name__)
    def changeEvent(self, event: Any) -> None:
        """Handle window state change events.
        
        Refreshes UI when window is restored from minimized state.
        
        Args:
            event: Change event.
        """
        if event.type() == QEvent.WindowStateChange:
            if event.oldState() == Qt.WindowMinimized:
                if getattr(self.tbw_project.currentWidget(), "refreshStatus", "valid") == "invalid":
                    self.tbw_project.currentWidget().refreshUI()

    @err_catcher(name=__name__)
    def refreshUiTriggered(self, state: Optional[bool] = None) -> None:
        """Handle refresh UI action trigger.
        
        Clears config cache if enabled and refreshes all tabs.
        
        Args:
            state: Action state (unused).
        """
        if self.act_clearConfigCache.isChecked():
            self.core.configs.clearCache()

        self.core.configs.clearCache(path=self.core.userini, persistent=True)
        if hasattr(self, "w_projects"):
            self.w_projects.invalidateProjects()

        self.core.callback(name="onProjectBrowserRefreshUiTriggered", args=[self])
        self.refreshUI()

    @err_catcher(name=__name__)
    def refreshUI(self) -> None:
        """Refresh all browser tabs.
        
        Marks tabs as invalid and refreshes the current visible tab.
        """
        if not self.checkVisibleTabs():
            return

        self.setEnabled(False)
        QCoreApplication.processEvents()

        for idx in range(self.tbw_project.count()):
            self.tbw_project.widget(idx).refreshStatus = "invalid"

        if self.isVisible() and not self.isMinimized():
            cw = self.tbw_project.currentWidget()
            if hasattr(cw, "refreshUI"):
                cw.refreshUI()

        self.core.callback(name="onProjectBrowserRefreshUI", args=[self])
        self.setEnabled(True)

    @err_catcher(name=__name__)
    def getLocationIcon(self, name: str) -> Optional[Any]:
        """Get icon for a storage location.
        
        Args:
            name: Location name ("global", "local", etc.).
            
        Returns:
            QIcon for the location, or None.
        """
        icon = None
        if name == "global":
            icon = QIcon(os.path.join(self.core.prismRoot, "Scripts", "UserInterfacesPrism", "global.png"))
        elif name == "local":
            icon = QIcon(os.path.join(self.core.prismRoot, "Scripts", "UserInterfacesPrism", "local.png"))
        else:
            result = self.core.callback("getLocationIcon", {"name": name})
            for res in result:
                if res:
                    icon = res

        return icon

    @err_catcher(name=__name__)
    def getContextMenu(self, menuType: str, **kwargs: Any) -> Optional[Any]:
        """Get a context menu of specified type.
        
        Args:
            menuType: Type of menu to create.
            **kwargs: Additional menu parameters.
            
        Returns:
            QMenu instance or None.
        """
        menu = None
        if menuType == "refresh":
            menu = self.getRefreshMenu(**kwargs)

        return menu

    @err_catcher(name=__name__)
    def showContextMenu(self, menuType: str, **kwargs: Any) -> None:
        """Show a context menu of specified type.
        
        Args:
            menuType: Type of menu to show.
            **kwargs: Additional menu parameters.
        """
        menu = self.getContextMenu(menuType, **kwargs)
        self.core.callback(
            name="projectBrowserContextMenuRequested",
            args=[self, menuType, menu],
        )
        if not menu or menu.isEmpty():
            return

        menu.exec_(QCursor.pos())

    @err_catcher(name=__name__)
    def getRefreshMenu(self) -> Any:
        """Get the refresh context menu.
        
        Returns:
            QMenu with refresh options.
        """
        menu = QMenu(self)
        menu.addAction("Clear configcache", lambda: self.core.configs.clearCache(persistent=True))
        menu.addActions(self.b_refreshTabs.actions())
        return menu

    @err_catcher(name=__name__)
    def triggerOpen(self, checked: bool = False) -> None:
        """Handle "Open on start" action toggle.
        
        Args:
            checked: Whether action is checked.
        """
        self.core.setConfig("globals", "showonstartup", checked)

    @err_catcher(name=__name__)
    def triggerUpdates(self, checked: bool = False) -> None:
        """Handle "Check for updates" action toggle.
        
        Args:
            checked: Whether action is checked.
        """
        self.core.setConfig("globals", "check_import_versions", checked)

    @err_catcher(name=__name__)
    def triggerFrameranges(self, checked: bool = False) -> None:
        """Handle "Check frameranges" action toggle.
        
        Args:
            checked: Whether action is checked.
        """
        self.core.setConfig("globals", "checkframeranges", checked)

    @err_catcher(name=__name__)
    def triggerShowFileSizes(self, checked: bool = False) -> None:
        """Handle "Show file sizes" action toggle.
        
        Args:
            checked: Whether action is checked.
        """
        self.core.setConfig("globals", "showFileSizes", checked)
        self.refreshUI()

    @err_catcher(name=__name__)
    def triggerRememberTab(self, checked: bool = False) -> None:
        """Handle "Remember active tab" action toggle.
        
        Args:
            checked: Whether action is checked.
        """
        self.core.setConfig("globals", "rememberTab", checked)

    @err_catcher(name=__name__)
    def triggerRememberWidgetSizes(self, checked: bool = False) -> None:
        """Handle "Remember widget sizes" action toggle.
        
        Args:
            checked: Whether action is checked.
        """
        self.core.setConfig("browser", "rememberWidgetSizes", checked)

    @err_catcher(name=__name__)
    def triggerClearConfigCacheOnRefresh(self, checked: bool = False) -> None:
        """Handle "Clear config cache on refresh" action toggle.
        
        Args:
            checked: Whether action is checked.
        """
        self.core.setConfig("browser", "clearConfigCacheOnRefresh", checked)

    @err_catcher(name=__name__)
    def triggerCloseLoad(self, checked: bool = False) -> None:
        """Handle "Close after load" action toggle.
        
        Args:
            checked: Whether action is checked.
        """
        self.core.setConfig("browser", self.closeParm, checked)

    @err_catcher(name=__name__)
    def showTab(self, tab: str) -> bool:
        """Show a specific tab by name.
        
        Args:
            tab: Tab type name to show.
            
        Returns:
            True if tab was found and shown, False otherwise.
        """
        if tab == self.tbw_project.currentWidget().property("tabType"):
            return True
        else:
            for i in range(self.tbw_project.count()):
                if self.tbw_project.widget(i).property("tabType") == tab:
                    idx = i
                    break
            else:
                return False

            self.tbw_project.setCurrentIndex(idx)
            return True


class UserWidget(QDialog):
    """Widget for changing the current user.
    
    Floating widget that appears from the user button in the menu bar.
    
    Attributes:
        signalShowing (Signal): Emitted when widget is shown.
        origin: Parent ProjectBrowser instance.
        core: Prism core instance.
        allowClose (bool): Whether widget can be closed on focus loss.
    """

    signalShowing = Signal()

    def __init__(self, origin: Any) -> None:
        """Initialize the user widget.
        
        Args:
            origin: Parent ProjectBrowser instance.
        """
        super(UserWidget, self).__init__()
        self.origin = origin
        self.core = origin.core
        self.allowClose = True
        self.core.parentWindow(self, parent=origin)
        self.setupUi()

    @err_catcher(name=__name__)
    def focusInEvent(self, event: Any) -> None:
        """Handle focus in event.
        
        Args:
            event: Focus event.
        """
        self.activateWindow()

    @err_catcher(name=__name__)
    def focusOutEvent(self, event: Any) -> None:
        """Handle focus out event.
        
        Closes widget if focus is lost and close is allowed.
        
        Args:
            event: Focus event.
        """
        if self.allowClose and not self.e_user.hasFocus() and not self.e_abbreviation.hasFocus():
            self.close()

    @err_catcher(name=__name__)
    def showWidget(self) -> None:
        """Show the user widget near the user button.
        """
        self.setWindowFlags(self.windowFlags() | Qt.FramelessWindowHint)
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self.setStyleSheet("QDialog { border: 1px solid rgb(70, 90, 120); }")
        self.refreshUi()
        self.show()
        self.allowClose = False
        self.e_user.setFocus()
        QApplication.processEvents()
        self.allowClose = True

        if not hasattr(self, "baseWidth"):
            self.baseWidth = self.width()

        self.resize(self.baseWidth + 100, self.height())

    @err_catcher(name=__name__)
    def setupUi(self) -> None:
        """Set up the user widget UI.
        """
        self.setFocusPolicy(Qt.StrongFocus)

        self.lo_main = QGridLayout()
        self.setLayout(self.lo_main)

        self.l_user = QLabel("Username:")
        self.e_user = QLineEdit()
        self.e_user.installEventFilter(self)
        self.l_abbreviation = QLabel("Abbreviation:")
        self.e_abbreviation = QLineEdit()
        self.e_abbreviation.installEventFilter(self)
        self.sp_apply = QSpacerItem(0, 0, QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.b_apply = QPushButton("Apply")
        self.b_apply.setFocusProxy(self)

        readOnly = self.core.users.isUserReadOnly()
        abbrReadOnly = self.core.users.isAbbreviationReadOnly()
        self.e_user.setReadOnly(readOnly)
        self.e_abbreviation.setReadOnly(readOnly or abbrReadOnly)

        self.lo_main.addWidget(self.l_user, 0, 0)
        self.lo_main.addWidget(self.e_user, 0, 1, 1, 2)
        self.lo_main.addWidget(self.l_abbreviation, 1, 0)
        self.lo_main.addWidget(self.e_abbreviation, 1, 1, 1, 2)
        if not readOnly:
            self.lo_main.addItem(self.sp_apply, 2, 1)
            self.lo_main.addWidget(self.b_apply, 2, 2)

        self.e_user.textChanged.connect(self.onUserChanged)
        self.b_apply.clicked.connect(self.onApply)

    @err_catcher(name=__name__)
    def eventFilter(self, target: Any, event: Any) -> bool:
        """Filter events for child widgets.
        
        Args:
            target: Event target.
            event: Event to filter.
            
        Returns:
            False to allow event processing.
        """
        try:
            if event.type() == QEvent.Type.FocusOut:
                self.focusOutEvent(event)
        except:
            pass

        return False

    @err_catcher(name=__name__)
    def refreshUi(self) -> None:
        """Refresh the UI with current user info.
        """
        self.e_user.setText(self.core.username)
        self.e_abbreviation.setText(self.core.user)

    @err_catcher(name=__name__)
    def showEvent(self, event: Any) -> None:
        """Handle show event.
        
        Emits signalShowing.
        
        Args:
            event: Show event.
        """
        self.signalShowing.emit()

    @err_catcher(name=__name__)
    def onUserChanged(self, text: str) -> None:
        """Handle username text change.
        
        Updates abbreviation field based on new username.
        
        Args:
            text: New username text.
        """
        abbr = self.core.users.getUserAbbreviation(userName=text, fromConfig=False)
        self.e_abbreviation.setText(abbr)

    @err_catcher(name=__name__)
    def onApply(self) -> None:
        """Apply user changes and close widget.
        """
        user = self.e_user.text()
        abbr = self.e_abbreviation.text()

        if not user:
            msg = "Invalid username."
            self.core.popup(msg)
            return

        if not abbr:
            msg = "Invalid abbreviation."
            self.core.popup(msg)
            return

        self.core.users.setUser(user)
        self.core.users.setUserAbbreviation(abbr)
        self.close()
        self.origin.refreshUser()


if __name__ == "__main__":
    qapp = QApplication(sys.argv)
    pc = PrismCore.PrismCore(prismArgs=["loadProject", "noProjectBrowser"])
    pc.projectBrowser()
    sys.exit(qapp.exec_())
