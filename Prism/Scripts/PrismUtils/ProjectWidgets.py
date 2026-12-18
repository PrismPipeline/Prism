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

import ast
import os
import sys
import copy
import re
import time
import json
import tokenize
import io
import html
from typing import Optional, Dict, List, Any, Union

from qtpy.QtCore import *
from qtpy.QtGui import *
from qtpy.QtWidgets import *

from PrismUtils import PrismWidgets
from PrismUtils.Decorators import err_catcher

from UserInterfacesPrism import CreateProject_ui


class SanityCheckSettings(QWidget):
    """External Python is imported only on explicit reload."""

    def __init__(self, core, projectPath=None, parent=None):
        super(SanityCheckSettings, self).__init__(parent)
        self.core = core
        self.projectPath = projectPath
        self.projectConfig = getattr(parent, "projectConfig", None)
        self.editors = {}
        self.settings = {}
        layout = QVBoxLayout(self)
        self.enabled = QCheckBox("Enable Sanity Checks before publishing")
        self.enabled.setToolTip(
            "Run the framework before every State Manager publish. Individual-state execution "
            "uses the existing state checks. Disable to keep the legacy publish checks.")
        layout.addWidget(self.enabled)
        self.settingsPanel = QWidget()
        layout.addWidget(self.settingsPanel)
        layout = QVBoxLayout(self.settingsPanel)
        layout.setContentsMargins(0, 0, 0, 0)
        self.allowFailedChecks = QCheckBox("Allow to continue with failed checks")
        self.allowFailedChecks.setToolTip(
            "Allow publishing despite failed checks with error severity. "
            "Check execution, discovery and configuration errors still block publishing.")
        self.pauseWarnings = QCheckBox("Pause when warnings are found")
        self.pauseWarnings.setToolTip(
            "Pause publishing to review and acknowledge non-blocking warning or failed-check findings. "
            "Headless publishing stops when acknowledgement is needed. "
            "Disable to continue automatically when no blocking errors remain.")
        layout.addWidget(self.allowFailedChecks)
        layout.addWidget(self.pauseWarnings)
        pathsHeader = QHBoxLayout()
        pathsHeader.addWidget(QLabel("Additional Sanity Check search paths:"))
        pathsHeader.addStretch()
        self.b_addPath = self.toolButton("add.png", "Add sanity check search path...", self.addDirectory)
        self.b_removePath = self.toolButton("remove.png", "Remove selected search paths", self.removeDirectories)
        self.b_reload = self.toolButton("refresh.png", "Reload sanity checks", self.reloadChecks)
        for button in (self.b_addPath, self.b_removePath, self.b_reload):
            pathsHeader.addWidget(button)
        layout.addLayout(pathsHeader)
        self.paths = QListWidget()
        self.paths.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.paths.setDragDropMode(QAbstractItemView.InternalMove)
        self.paths.setContextMenuPolicy(Qt.CustomContextMenu)
        self.paths.customContextMenuRequested.connect(self.pathsRightClicked)
        self.paths.itemSelectionChanged.connect(
            lambda: self.b_removePath.setEnabled(bool(self.paths.selectedItems())))
        self.paths.setMaximumHeight(110)
        self.b_removePath.setEnabled(False)
        layout.addWidget(self.paths)
        self.l_checksTitle = QLabel("Registered Sanity Checks:")
        checksHeader = QHBoxLayout()
        checksHeader.addWidget(self.l_checksTitle)
        checksHeader.addStretch()
        self.b_addCheck = self.toolButton("add.png", "Add custom sanity check...", self.addCustomCheck)
        checksHeader.addWidget(self.b_addCheck)
        self.checks = QTreeWidget()
        self.checks.setHeaderLabels(["Enabled", "Name", "Severity", "Options", "Source", "Edit"])
        self.checks.setContextMenuPolicy(Qt.CustomContextMenu)
        self.checks.customContextMenuRequested.connect(self.checksRightClicked)
        self.checks.setRootIsDecorated(False)
        self.checks.setColumnWidth(0, 65)
        self.checks.setColumnWidth(1, 260)
        self.checks.setColumnWidth(2, 135)
        self.checks.setColumnWidth(3, 65)
        self.checks.setColumnWidth(5, 45)
        self.checks.header().setStretchLastSection(False)
        self.checks.header().setSectionResizeMode(4, QHeaderView.Stretch)
        layout.addLayout(checksHeader)
        layout.addWidget(self.checks)
        self.errors = QLabel()
        self.errors.setWordWrap(True)
        layout.addWidget(self.errors)
        self.enabled.toggled.connect(self.settingsPanel.setEnabled)
        self.settingsPanel.setEnabled(self.enabled.isChecked())

    def toolButton(self, icon, tooltip, callback):
        button = QToolButton()
        button.setFocusPolicy(Qt.NoFocus)
        button.setToolButtonStyle(Qt.ToolButtonIconOnly)
        button.setToolTip(tooltip)
        path = os.path.join(self.core.prismRoot, "Scripts", "UserInterfacesPrism", icon)
        button.setIcon(self.core.media.getColoredIcon(path))
        button.clicked.connect(callback)
        return button

    def projectCheckPath(self):
        from PrismUtils.SanityChecks import SanityChecks

        if not self.projectPath:
            return ""
        return SanityChecks(self.core).getProjectCheckPath(self.projectPath, self.projectConfig)

    def resolvePath(self, path):
        path = os.path.expanduser(os.path.expandvars(path))
        if not os.path.isabs(path) and self.projectPath:
            path = os.path.join(self.projectPath, path)
        return os.path.normcase(os.path.realpath(path)) if os.path.isabs(path) else os.path.normcase(os.path.normpath(path))

    def addSearchPath(self, path):
        resolved = self.resolvePath(path)
        for index in range(self.paths.count()):
            if self.resolvePath(self.paths.item(index).text()) == resolved:
                return
        item = QListWidgetItem(path, self.paths)
        item.setToolTip(resolved)
        item.setFlags(item.flags() | Qt.ItemIsEditable)

    def addDirectory(self):
        path = QFileDialog.getExistingDirectory(self, "Trusted sanity check directory", self.projectPath or "")
        if path:
            self.addSearchPath(path)

    def removeDirectories(self):
        for item in self.paths.selectedItems():
            self.paths.takeItem(self.paths.row(item))

    def createPathsMenu(self):
        menu = QMenu(self)
        for text, button, callback in (
            ("Add...", self.b_addPath, self.addDirectory),
            ("Remove Selected", self.b_removePath, self.removeDirectories),
            ("Reload Checks", self.b_reload, self.reloadChecks),
        ):
            action = menu.addAction(button.icon(), text)
            action.setToolTip(button.toolTip())
            action.setEnabled(button.isEnabled())
            action.triggered.connect(callback)
        return menu

    def pathsRightClicked(self, pos):
        item = self.paths.itemAt(pos)
        if item and not item.isSelected():
            self.paths.setCurrentItem(item)
        menu = self.createPathsMenu()
        menu.exec_(self.paths.viewport().mapToGlobal(pos))

    def loadSettings(self, settings):
        from PrismUtils.SanityChecks import SanityChecks, validateSanitySettings

        self.settings = copy.deepcopy(settings)
        try:
            validateSanitySettings(settings)
        except ValueError as error:
            self.errors.setText(str(error))
            self.setEnabled(False)
            return
        self.setEnabled(True)
        self.enabled.setChecked(settings.get("enabled", False))
        self.settingsPanel.setEnabled(self.enabled.isChecked())
        self.allowFailedChecks.setChecked(not settings.get("blockErrors", True))
        self.pauseWarnings.setChecked(settings.get("warningPolicy", "acknowledge") == "acknowledge")
        self.paths.clear()
        default_path = self.projectCheckPath()
        paths = settings.get("searchPaths")
        if paths is None:
            paths = [os.path.relpath(default_path, self.projectPath)] if default_path else []
        for path in paths:
            self.addSearchPath(path)
        registry = SanityChecks(self.core).discoverValidators(dict(settings, searchPaths=[]), self.projectPath, self.projectConfig)
        self.populateChecks(registry, settings)

    def populateChecks(self, registry, settings):
        self.registry = registry
        self.checks.clear()
        configs = settings.get("checks", {})
        for check_id in sorted(set(registry.validators) | set(configs)):
            validator = registry.validators.get(check_id)
            config = configs.get(check_id, {})
            item = QTreeWidgetItem(self.checks)
            item.setText(1, "%s" % (validator.label if validator else "Unavailable / not loaded"))
            item.setData(0, Qt.UserRole, check_id)
            item.setCheckState(0, Qt.Checked if config.get("enabled", validator.enabled if validator else True) else Qt.Unchecked)
            severity = QComboBox()
            defaultSeverity = validator.severity if validator else "error"
            for value in ("info", "warning", "error"):
                severity.addItem(value.title(), value)
            severity.setCurrentIndex(severity.findData(config.get("severity", defaultSeverity)))
            severity.setToolTip("Override the severity of failed findings. Framework errors always block publishing.")
            self.checks.setItemWidget(item, 2, severity)
            if validator:
                item.setToolTip(1, "%s\n%s\nApplications: %s\nScopes: %s" % (
                    check_id, validator.description, ", ".join(validator.applications) or "All", ", ".join(validator.scopes)))

            item.setText(4, registry.sources.get(check_id, "Reload checks to discover this source"))
            item.setToolTip(4, item.text(4))
            item.setData(3, Qt.UserRole, copy.deepcopy(config.get("options", {})))
            if validator and validator.options:
                options = self.toolButton("configure.png", "Edit sanity check JSON options...",
                                          lambda checked=False, row=item: self.editOptions(row))
                self.checks.setItemWidget(item, 3, options)
                item.setToolTip(3, "Defaults: " + json.dumps(validator.options))
            source = registry.sources.get(check_id, "")
            if os.path.isabs(source) and source.lower().endswith(".py"):
                edit = self.toolButton("edit.png", "Edit sanity check Python file...",
                                       lambda checked=False, path=source: self.editCheck(path))
                self.checks.setItemWidget(item, 5, edit)
        self.errors.setText("\n".join(result.message for result in registry.errors))

    def editOptions(self, item):
        validator = self.registry.validators.get(item.data(0, Qt.UserRole))
        if not validator or not validator.options:
            return
        dialog = SanityCheckOptionsDialog(self.core, validator, item.data(3, Qt.UserRole), self)
        if dialog.exec_() == QDialog.Accepted:
            item.setData(3, Qt.UserRole, dialog.options)

    def createChecksMenu(self, item):
        menu = QMenu(self)
        check_id = item.data(0, Qt.UserRole) if item else None
        source = self.registry.sources.get(check_id, "")
        if os.path.isabs(source) and source.lower().endswith(".py"):
            action = menu.addAction("Open in File Explorer")
            action.triggered.connect(lambda: self.core.openFolder(source))
        return menu

    def checksRightClicked(self, pos):
        item = self.checks.itemAt(pos)
        if item:
            self.checks.setCurrentItem(item)
        menu = self.createChecksMenu(item)
        if not menu.isEmpty():
            menu.exec_(self.checks.viewport().mapToGlobal(pos))

    def getSettings(self):
        from PrismUtils.SanityChecks import validateSanitySettings

        if not self.isEnabled():
            validateSanitySettings(self.settings)
        settings = copy.deepcopy(self.settings)
        settings.update(schemaVersion=1, enabled=self.enabled.isChecked(),
                        blockErrors=not self.allowFailedChecks.isChecked(),
                        warningPolicy="acknowledge" if self.pauseWarnings.isChecked() else "continue",
                        searchPaths=[self.paths.item(index).text().strip() for index in range(self.paths.count())])
        configs = settings.setdefault("checks", {})
        for index in range(self.checks.topLevelItemCount()):
            item = self.checks.topLevelItem(index)
            check_id = item.data(0, Qt.UserRole)
            config = configs.setdefault(check_id, {})
            config["enabled"] = item.checkState(0) == Qt.Checked
            config["severity"] = self.checks.itemWidget(item, 2).currentData()
            config["options"] = copy.deepcopy(item.data(3, Qt.UserRole))
            validator = self.registry.validators.get(check_id)
            if validator:
                config["applications"] = list(validator.applications)
                if not isinstance(config["options"], dict):
                    raise ValueError("%s: options must be a JSON object." % check_id)
                validator.validate_options(config["options"])
        return validateSanitySettings(settings)

    def reloadChecks(self):
        from PrismUtils.SanityChecks import SanityChecks

        try:
            settings = self.getSettings()
        except ValueError as error:
            self.core.popup(str(error))
            return

        registry = SanityChecks(self.core).discoverValidators(settings, self.projectPath, self.projectConfig)
        self.settings = settings
        self.populateChecks(registry, settings)

    def addCustomCheck(self):
        path = self.projectCheckPath()
        if not path:
            self.core.popup("Save the project before creating a project sanity check.")
            return
        dialog = PrismWidgets.CreateItem(core=self.core, showType=False, valueRequired=True, validate=False)
        self.core.parentWindow(dialog, parent=self)
        dialog.setWindowTitle("Create Sanity Check")
        dialog.l_item.setText("Check Name:")
        dialog.buttonBox.buttons()[0].setText("Create")
        dialog.e_item.setFocus()
        if dialog.exec_():
            self.createCustomCheck(dialog.e_item.text())

    def createCustomCheck(self, name):
        path = self.projectCheckPath()
        if not path:
            self.core.popup("Save the project before creating a project sanity check.")
            return
        try:
            self.getSettings()
        except ValueError as error:
            self.core.popup(str(error))
            return
        name = name.strip()
        slug = re.sub(r"[^a-zA-Z0-9]+", "_", name).strip("_").lower()
        if not slug:
            self.core.popup("Enter a check name containing letters or numbers.")
            return
        check_id = "project." + slug
        if check_id in self.registry.validators or check_id in self.settings.get("checks", {}):
            self.core.popup("A sanity check with this ID already exists:\n%s" % check_id)
            return
        filename = os.path.join(path, "validate_%s.py" % slug)
        class_name = "Validate" + "".join(part.capitalize() for part in slug.split("_"))
        content = (
            "from PrismUtils.SanityChecks import Validator, ValidationResult\n\n\n"
            "class %s(Validator):\n"
            "    id = %r\n"
            "    label = %r\n"
            "    order = 60\n\n"
            "    def validate(self, context):\n"
            "        return ValidationResult(\n"
            "            \"skipped\", \"This check has not been implemented yet.\"\n"
            "        )\n"
        ) % (class_name, check_id, name)
        try:
            os.makedirs(path, exist_ok=True)
            with open(filename, "x", encoding="utf-8") as stream:
                stream.write(content)
        except OSError as error:
            self.core.popup("Failed to create sanity check:\n\n%s\n\n%s" % (filename, error))
            return
        self.addSearchPath(os.path.relpath(path, self.projectPath))
        self.reloadChecks()
        self.editCheck(filename)
        return filename

    def editCheck(self, filepath):
        key = os.path.normcase(os.path.realpath(filepath))
        editor = self.editors.get(key)
        if editor:
            editor.show()
            editor.raise_()
            editor.activateWindow()
            return editor
        try:
            editor = SanityCheckEditor(self.core, filepath, self)
        except (OSError, UnicodeError, SyntaxError, LookupError) as error:
            self.core.popup("Failed to read sanity check:\n\n%s\n\n%s" % (filepath, error))
            return
        editor.saved.connect(self.reloadChecks)
        editor.finished.connect(lambda result: self.editors.pop(key, None))
        self.editors[key] = editor
        editor.show()
        return editor


class SanityCheckOptionsDialog(QDialog):
    def __init__(self, core, validator, options, parent=None):
        super(SanityCheckOptionsDialog, self).__init__(parent)
        self.core = core
        self.validator = validator
        self.options = copy.deepcopy(options)
        self.setWindowTitle("Sanity Check Options - " + validator.label)
        self.resize(560, 400)
        layout = QVBoxLayout(self)
        description = QLabel("Edit the JSON options for this check. Missing keys use the check defaults.")
        description.setWordWrap(True)
        layout.addWidget(description)
        self.code = QPlainTextEdit()
        self.code.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        effective = copy.deepcopy(validator.options)
        effective.update(options)
        self.code.setPlainText(json.dumps(effective, indent=4))
        layout.addWidget(self.code)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def accept(self):
        try:
            options = json.loads(self.code.toPlainText())
            if not isinstance(options, dict):
                self.core.popup("Check options must be a JSON object.")
                return
            self.validator.validate_options(options)
        except ValueError as error:
            self.core.popup("Invalid sanity check options:\n\n%s" % error)
            return
        self.options = options
        super(SanityCheckOptionsDialog, self).accept()


class SanityCheckEditor(QDialog):
    saved = Signal()

    def __init__(self, core, filepath, parent=None):
        super(SanityCheckEditor, self).__init__(parent)
        self.core = core
        self.filepath = filepath
        with tokenize.open(filepath) as stream:
            self.encoding = stream.encoding
            self.originalText = stream.read()

        self.setWindowTitle("Edit Sanity Check - " + os.path.basename(filepath))
        self.resize(850, 650)
        layout = QVBoxLayout(self)
        label = QLabel(filepath)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        label.setWordWrap(True)
        header = QHBoxLayout()
        header.addWidget(label, 1)
        self.examplesButton = QPushButton("Load Example")
        self.examplesButton.setToolTip("Replace the editor contents with an example. Save to update the check file.")
        self.examplesMenu = QMenu(self.examplesButton)
        for name in ("Minimal", "Check object exists", "Extensive"):
            action = self.examplesMenu.addAction(name)
            action.triggered.connect(lambda checked=False, example=name: self.loadExample(example))
        self.examplesButton.setMenu(self.examplesMenu)
        header.addWidget(self.examplesButton, 0, Qt.AlignTop)
        layout.addLayout(header)
        self.code = QPlainTextEdit()
        self.code.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.code.setPlainText(self.originalText)
        self.highlighter = self.core.pythonHighlighter(self.code.document())
        layout.addWidget(self.code)
        buttons = QDialogButtonBox()
        self.saveButton = buttons.addButton("Save", QDialogButtonBox.ActionRole)
        self.saveButton.clicked.connect(self.save)
        buttons.addButton(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.core.callback(name="onSanityCheckEditorOpen", args=[self])

    def loadExample(self, name):
        if self.code.toPlainText() != self.originalText:
            result = self.core.popupQuestion(
                "Replace your unsaved changes with this example?",
                buttons=["Replace", "Cancel"], default="Cancel", escapeButton="Cancel")
            if result != "Replace":
                return
        source = self.exampleSource(name)
        if source is None:
            return
        cursor = self.code.textCursor()
        cursor.beginEditBlock()
        cursor.select(QTextCursor.Document)
        cursor.insertText(source)
        cursor.endEditBlock()
        self.code.setTextCursor(cursor)

    def exampleSource(self, name):
        slug = re.sub(r"[^a-zA-Z0-9]+", "_", os.path.splitext(os.path.basename(self.filepath))[0])
        if slug.startswith("validate_"):
            slug = slug[len("validate_"):]
        slug = slug.strip("_").lower() or "custom_check"
        className = "Validate" + "".join(part.capitalize() for part in slug.split("_"))
        checkId, label = "project." + slug, slug.replace("_", " ").title()
        try:
            tree = ast.parse(self.originalText)
        except SyntaxError as error:
            self.core.popup("Cannot load an example from this check file:\n\n%s" % error)
            return
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and any(
                isinstance(base, ast.Name) and base.id == "Validator" or
                isinstance(base, ast.Attribute) and base.attr == "Validator"
                for base in node.bases
            ):
                className = node.name
                for statement in node.body:
                    if isinstance(statement, ast.Assign) and isinstance(statement.value, ast.Constant):
                        for target in statement.targets:
                            if isinstance(target, ast.Name) and isinstance(statement.value.value, str):
                                if target.id == "id":
                                    checkId = statement.value.value
                                elif target.id == "label":
                                    label = statement.value.value
                break
        imports = "from PrismUtils.SanityChecks import Validator, ValidationResult"
        prefix = ""
        if name == "Minimal":
            body = (
                '    def validate(self, context):\n'
                '        # Replace this with your read-only validation.\n'
                '        return ValidationResult("skipped", "This check has not been implemented yet.")\n'
            )
        elif name == "Check object exists":
            body = (
                '    applications = ("Maya", "Houdini", "Blender")\n'
                '    options = {"objectName": "example_object"}\n\n'
                '    def validate(self, context):\n'
                '        name = context.data["options"]["objectName"].strip()\n'
                '        if not name:\n'
                '            return ValidationResult("error", "Configure a non-empty objectName option.")\n'
                '        app = context.core.appPlugin.pluginName\n'
                '        if app == "Maya":\n'
                '            import maya.cmds as cmds\n'
                '            exists = cmds.objExists(name)\n'
                '        elif app == "Houdini":\n'
                '            import hou\n'
                '            exists = hou.node(name) is not None\n'
                '        elif app == "Blender":\n'
                '            import bpy\n'
                '            exists = bpy.data.objects.get(name) is not None\n'
                '        else:\n'
                '            return ValidationResult("skipped", "This application is not supported.")\n'
                '        return ValidationResult(\n'
                '            "passed" if exists else "failed",\n'
                '            "Object exists." if exists else "Required object was not found.",\n'
                '            details={"objectName": name, "application": app}, instance_label=name,\n'
                '        )\n'
            )
        elif name == "Extensive":
            imports += ", FixAction\nimport math"
            actionClass = className + "FPSAction"
            prefix = (
                'class %s(FixAction):\n'
                '    id = "set_fps"\n'
                '    label = "Set scene FPS"\n\n'
                '    def execute(self, context, result):\n'
                '        context.core.appPlugin.setFPS(context.core, result.details["expected"])\n\n\n'
            ) % actionClass
            body = (
                '    description = "Compare scene FPS with a configurable target and offer an explicit repair."\n'
                '    severity = "error"\n'
                '    scopes = ("scene",)\n'
                '    options = {"expectedFPS": 24.0, "tolerance": 0.001}\n'
                '    actions = (%s(),)\n\n'
                '    def validate(self, context):\n'
                '        core = context.core\n'
                '        if not getattr(core.appPlugin, "hasFrameRange", True):\n'
                '            return ValidationResult("skipped", "This application does not support scene FPS.")\n'
                '        options = context.data["options"]\n'
                '        expected, tolerance = options["expectedFPS"], options["tolerance"]\n'
                '        if not math.isfinite(expected) or expected <= 0 or not math.isfinite(tolerance) or tolerance < 0:\n'
                '            return ValidationResult("error", "Expected FPS must be positive and tolerance non-negative.")\n'
                '        current = core.getFPS()\n'
                '        if current is None or not math.isfinite(float(current)):\n'
                '            return ValidationResult("error", "Unable to read valid scene FPS.")\n'
                '        details = {"current": current, "expected": expected, "scene": context.scene.get("path")}\n'
                '        if abs(float(current) - expected) <= tolerance:\n'
                '            return ValidationResult("passed", "Scene FPS matches the target.", details=details)\n'
                '        actions = ["set_fps"] if callable(getattr(core.appPlugin, "setFPS", None)) else []\n'
                '        return ValidationResult(\n'
                '            "failed", "Scene FPS does not match the target.",\n'
                '            details=details, actions=actions,\n'
                '        )\n'
            ) % actionClass
        else:
            self.core.popup("Unknown sanity check example: %s" % name)
            return
        return ("%s\n\n\n%sclass %s(Validator):\n    id = %r\n    label = %r\n    order = 60\n\n%s"
                % (imports, prefix, className, checkId, label, body))

    def save(self):
        text = self.code.toPlainText()
        try:
            with tokenize.open(self.filepath) as stream:
                if stream.read() != self.originalText:
                    self.core.popup("The sanity check file changed outside this editor. Reopen it before saving.")
                    return False
            encoding, _ = tokenize.detect_encoding(io.BytesIO(text.encode("utf-8")).readline)
            if encoding == "utf-8" and self.encoding == "utf-8-sig":
                encoding = self.encoding
            data = text.encode(encoding)
            compile(data, self.filepath, "exec")
        except (OSError, SyntaxError, ValueError, UnicodeError, LookupError) as error:
            self.core.popup("Cannot save sanity check:\n\n%s" % error)
            return False

        file = QSaveFile(self.filepath)
        if not file.open(QIODevice.WriteOnly):
            self.core.popup("Failed to save sanity check:\n\n%s" % file.errorString())
            return False

        if file.write(data) != len(data):
            error = file.errorString()
            file.cancelWriting()
            self.core.popup("Failed to save sanity check:\n\n%s" % error)
            return False

        if not file.commit():
            self.core.popup("Failed to save sanity check:\n\n%s" % file.errorString())
            return False

        self.originalText = text
        self.encoding = encoding
        self.saved.emit()
        return True

    def reject(self):
        if self.code.toPlainText() != self.originalText:
            result = self.core.popupQuestion("Save changes to this sanity check?",
                                            buttons=["Save", "Discard", "Cancel"],
                                            default="Cancel", escapeButton="Cancel")
            if result == "Save":
                if not self.save():
                    return
            elif result != "Discard":
                return
        super(SanityCheckEditor, self).reject()


class SanityValidationDialog(QDialog):
    def __init__(self, core, origin=None, targets=None, trigger="manual", legacy=None, autoStart=True):
        super(SanityValidationDialog, self).__init__(getattr(core, "messageParent", None))
        self.core = core
        self.origin = origin
        self.targets = targets
        self.trigger = trigger
        self.legacy = legacy
        self.runner = None
        self.context = None
        self.iterator = None
        self.publishPopup = None
        self.setWindowTitle("Sanity Checks")
        self.resize(980, 620)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 16)
        layout.setSpacing(12)
        self.progress = QLabel("Ready to validate.")
        self.hidePassed = QCheckBox("Hide passed and skipped checks")
        self.hidePassed.setChecked(False)
        self.hidePassed.toggled.connect(self.filterResults)
        self.splitter = QSplitter(Qt.Horizontal)
        tablePanel = QWidget()
        tableLayout = QVBoxLayout(tablePanel)
        tableLayout.setContentsMargins(0, 0, 0, 0)
        tableLayout.addWidget(QLabel("Sanity Checks"))
        self.results = QTreeWidget()
        self.results.setHeaderLabels(["Status", "Check"])
        self.results.setRootIsDecorated(False)
        self.results.setUniformRowHeights(True)
        self.results.setStyleSheet("QTreeView::item { padding: 7px 4px; }")
        self.results.setColumnWidth(0, 60)
        self.results.header().setSectionResizeMode(0, QHeaderView.Fixed)
        self.results.currentItemChanged.connect(self.showDetails)
        self.results.itemSelectionChanged.connect(lambda: self.showDetails(self.results.currentItem()))
        self.results.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.results.setContextMenuPolicy(Qt.CustomContextMenu)
        self.results.customContextMenuRequested.connect(self.resultsRightClicked)
        tableLayout.addWidget(self.results, 1)
        self.splitter.addWidget(tablePanel)
        detailsPanel = QWidget()
        detailsLayout = QVBoxLayout(detailsPanel)
        detailsLayout.setContentsMargins(8, 0, 0, 0)
        detailsLayout.addWidget(QLabel("Check details"))
        self.details = QTextBrowser()
        self.details.setOpenLinks(False)
        detailsLayout.addWidget(self.details, 1)
        actions = QHBoxLayout()
        self.action = QComboBox()
        self.repair = QPushButton("Run Action")
        self.repair.clicked.connect(self.runAction)
        self.reveal = QPushButton("Reveal File")
        self.reveal.clicked.connect(self.revealFile)
        self.select = QPushButton("Select Object")
        self.select.clicked.connect(self.selectObject)
        for widget in (self.action, self.repair, self.reveal, self.select):
            actions.addWidget(widget)
        self.splitter.addWidget(detailsPanel)
        self.splitter.setSizes([400, 540])
        layout.addWidget(self.splitter, 1)
        controls = QHBoxLayout()
        controls.addWidget(self.hidePassed)
        controls.addStretch()
        controls.addLayout(actions)
        layout.addLayout(controls)
        self.summary = QLabel("Passed: 0   Failed: 0")
        summaryLayout = QVBoxLayout()
        summaryLayout.addWidget(self.progress)
        summaryLayout.addWidget(self.summary)
        layout.addLayout(summaryLayout)
        buttons = QHBoxLayout()
        self.rerun = QPushButton("Run Checks")
        self.rerun.clicked.connect(self.start)
        self.fixAll = QPushButton("Fix All (0)")
        self.fixAll.setToolTip("No failed checks with repair actions.")
        self.fixAll.clicked.connect(self.fixAllChecks)
        buttons.addWidget(self.rerun)
        buttons.addWidget(self.fixAll)
        buttons.addStretch()
        self.proceed = QPushButton("Continue Publish" if trigger == "publish" else "Continue Execution")
        self.proceed.setVisible(trigger != "manual")
        self.proceed.setEnabled(False)
        self.proceed.clicked.connect(self.accept)
        self.cancel = QPushButton("Close")
        self.cancel.clicked.connect(self.reject)
        for widget in (self.proceed, self.cancel):
            buttons.addWidget(widget)
        layout.addLayout(buttons)
        for button, icon in ((self.rerun, "play.png"), (self.fixAll, "tool_on.png"),
                             (self.proceed, "check.png"),
                             (self.repair, "tool_on.png"), (self.reveal, "folder.png"),
                             (self.select, "items.png")):
            button.setIcon(self.core.media.getColoredIcon(
                os.path.join(self.core.prismRoot, "Scripts", "UserInterfacesPrism", icon)))
        for button in (self.repair, self.reveal, self.select, self.fixAll):
            button.setEnabled(False)
        self.updateDetailActions()
        self.statusIcons = {}
        for status, color, symbol in (("passed", "#46b881", "\u2713"), ("failed", "#e56767", "!"),
                                      ("error", "#e56767", "!"), ("skipped", "#8a96a3", "-"),
                                      ("pending", "#8a96a3", "\u00b7")):
            pixmap = QPixmap(22, 22)
            pixmap.fill(Qt.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(color))
            painter.drawEllipse(2, 2, 18, 18)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(pixmap.rect(), Qt.AlignCenter, symbol)
            painter.end()
            self.statusIcons[status] = QIcon(pixmap)
        self.timer = QTimer(self)
        self.timer.setInterval(10)
        self.timer.timeout.connect(self.step)
        if trigger != "manual" and autoStart:
            self.start()
        elif trigger == "manual":
            self.showPendingChecks()

    def execPublish(self):
        loop = QEventLoop(self)
        self.finished.connect(loop.quit)
        self.setWindowModality(Qt.ApplicationModal)
        self.publishPopup = self.core.waitPopup(
            self.core, "Running sanity checks - please wait...", parent=self.origin, allowCancel=True)
        if self.origin is not None:
            self.origin.pubMsg = self.publishPopup
        self.publishPopup.createPopup()
        if self.publishPopup.msg:
            self.publishPopup.msg.setWindowModality(Qt.ApplicationModal)
        self.publishPopup.canceled.connect(self.reject)
        try:
            with self.publishPopup as popup:
                try:
                    if popup.isCanceled:
                        self.reject()
                    else:
                        if popup.msg:
                            button = QPushButton("Open Sanity Checks", popup.msg)
                            button.setIcon(self.rerun.icon())
                            button.setToolTip("Open the live sanity check results without restarting validation.")
                            button.clicked.connect(self.showPublishDetails)
                            layout = popup.msg.layout()
                            layout.addWidget(button, layout.rowCount(), 0, 1, layout.columnCount())
                        QTimer.singleShot(0, self.start)
                        loop.exec_()
                finally:
                    popup.canceled.disconnect(self.reject)
        finally:
            self.finished.disconnect(loop.quit)
        return self.result()

    def showPublishDetails(self):
        if self.publishPopup and self.publishPopup.msg:
            self.publishPopup.msg.hide()
        self.show()
        self.raise_()
        self.activateWindow()

    def showPendingChecks(self):
        from PrismUtils.SanityChecks import ValidationRunner, ValidationRegistry

        try:
            settings = self.core.sanities.getValidationSettings()
            registry = self.core.sanities.discoverValidators(settings)
        except Exception as error:
            registry = ValidationRegistry()
            registry.error("Unable to discover sanity checks.", details=str(error))
        self.runner = ValidationRunner(registry)
        self.resultCount = 0
        self.addPendingResults()
        self.appendResults()

    def addPendingResults(self):
        from PrismUtils.SanityChecks import ValidationResult

        existing = {result.validator_id for result in self.runner.report.results}
        for validator in sorted(self.runner.registry.validators.values(), key=lambda check: (check.order, check.id)):
            if validator.id not in existing:
                self.runner.report.results.append(ValidationResult(
                    "pending", "This check has not run yet.", validator_id=validator.id,
                    source=self.runner.registry.sources[validator.id]))

    def start(self, check_ids=None):
        check_ids = set(check_ids) if check_ids else None
        retained = []
        if check_ids and self.runner and self.context and (
                self.core.prismIni == self.projectConfig and
                self.core.getCurrentFileName() == self.context.scene.get("path")):
            retained = [result for result in self.runner.report.results
                        if result.validator_id and result.validator_id not in check_ids]
        elif check_ids and self.runner and self.context is None:
            retained = [result for result in self.runner.report.results
                        if result.validator_id and result.validator_id not in check_ids]
        elif check_ids:
            check_ids = None
        self.timer.stop()
        self.core.sanities.lastReport = None
        self.proceed.setEnabled(False)
        self.repair.setEnabled(False)
        self.reveal.setEnabled(False)
        self.select.setEnabled(False)
        self.updateDetailActions()
        self.rerun.setEnabled(False)
        self.fixAll.setEnabled(False)
        self.fixAll.setText("Fix All (0)")
        self.fixAll.setToolTip("No failed checks with repair actions.")
        self.summary.setText("Passed: 0   Failed: 0")
        self.cancel.setText("Cancel")
        self.progress.setText("Preparing validation...")
        self.progress.setStyleSheet("")
        self.results.clear()
        self.resultCount = 0
        self.resultGroups = {}
        self.details.clear()
        self.projectConfig = self.core.prismIni
        self.runner, self.context = self.core.sanities.prepareValidation(
            origin=self.origin, targets=self.targets, trigger=self.trigger, legacy=self.legacy)
        self.runner.report.results.extend(retained)
        self.addPendingResults()
        self.selectedCheckIds = check_ids
        self.pendingResults = [result for result in self.runner.report.results if result.status == "pending"]
        self.runner.report.results = [result for result in self.runner.report.results if result.status != "pending"]
        self.iterator = self.runner.iterate(self.context, validator_ids=check_ids)
        for result in self.pendingResults:
            self.addResultItem(result)
        self.appendResults()
        self.timer.start()

    def step(self):
        if self.core.prismIni != self.projectConfig or (
                "path" in self.context.scene and self.core.getCurrentFileName() != self.context.scene["path"]):
            self.context.cancelled = True
        try:
            next(self.iterator)
            self.appendResults()
            self.progress.setText("Checking: %s (%s results)" %
                                  (self.runner.current_check, len(self.runner.report.results)))
            if self.publishPopup and self.publishPopup.msg:
                self.publishPopup.msg.setText("Running sanity checks: %s - please wait..." %
                                              self.runner.current_check)
        except StopIteration:
            self.timer.stop()
            report = self.runner.report
            completed = {result.validator_id for result in report.results}
            report.results.extend(result for result in self.pendingResults if result.validator_id not in completed)
            report.complete = report.complete and not any(result.status == "pending" for result in report.results)
            self.core.sanities.lastReport = report
            self.rerun.setEnabled(True)
            self.rerun.setText("Run Again")
            self.cancel.setText("Close")
            self.progress.setText("Validation cancelled." if report.cancelled else
                                  "Validation passed." if report.passed else
                                  "Validation completed with issues." if report.has_issues else
                                  "Some checks have not run yet.")
            color = "#8a96a3" if report.cancelled else "#e56767" if report.has_issues else "#46b881" if report.passed else "#8a96a3"
            self.progress.setStyleSheet("font-weight: bold; color: %s;" % color)
            self.appendResults()
            self.showDetails(self.results.currentItem())
            self.proceed.setEnabled(report.can_continue(self.context.settings))
            autoContinue = report.can_continue(self.context.settings) and (
                not report.requires_acknowledgement or self.context.settings.get("warningPolicy") == "continue")
            if self.trigger == "publish" and not autoContinue:
                self.showPublishDetails()
            if self.trigger != "manual" and autoContinue:
                self.accept()

    def appendResults(self):
        for result in self.runner.report.results[self.resultCount:]:
            self.addResultItem(result)
        self.resultCount = len(self.runner.report.results)
        self.filterResults()
        self.updateSummary()

    def addResultItem(self, result):
        validator = self.runner.registry.validators.get(result.validator_id)
        label = validator.label if validator else "Validation setup"
        item = None
        insertIndex = self.results.topLevelItemCount()
        key = self.resultSortKey(result)
        for index in range(self.results.topLevelItemCount()):
            existing = self.results.topLevelItem(index)
            previous = existing.data(0, Qt.UserRole)
            if previous.status == "pending" and previous.validator_id == result.validator_id:
                item = existing
                break
            if insertIndex == self.results.topLevelItemCount() and self.resultSortKey(previous) > key:
                insertIndex = index
        if item is None:
            item = QTreeWidgetItem(["", label])
            self.results.insertTopLevelItem(insertIndex, item)
        item.setData(0, Qt.UserRole, result)
        item.setIcon(0, self.statusIcons[result.status])
        item.setToolTip(0, "Not run" if result.status == "pending" else result.status.title())
        item.setToolTip(1, result.message)

    def resultSortKey(self, result):
        validator = self.runner.registry.validators.get(result.validator_id)
        return (validator.order if validator else float("-inf"), result.validator_id or "")

    def filterResults(self):
        for index in range(self.results.topLevelItemCount()):
            item = self.results.topLevelItem(index)
            result = item.data(0, Qt.UserRole)
            hidden = self.hidePassed.isChecked() and result.status in ("passed", "skipped")
            item.setHidden(hidden)
            if hidden and self.results.currentItem() is item:
                self.results.setCurrentItem(None)

    def repairableResults(self):
        if not self.runner:
            return []
        results = []
        for result in self.runner.report.results:
            validator = self.runner.registry.validators.get(result.validator_id)
            if result.status == "failed" and validator:
                actions = [action for action in validator.actions if action.id in result.actions]
                if actions:
                    results.append((result, actions[0]))
        return results

    def updateSummary(self):
        states = {}
        for result in self.runner.report.results:
            key = result.validator_id or result.source or result.message
            states.setdefault(key, []).append(result.status)
        failed = sum(any(status in ("failed", "error") for status in statuses) for statuses in states.values())
        passed = sum("passed" in statuses and not any(status in ("failed", "error") for status in statuses)
                     for statuses in states.values())
        self.summary.setText("Passed: %s   Failed: %s" % (passed, failed))
        names = list(dict.fromkeys(self.runner.registry.validators[result.validator_id].label
                                   for result, action in self.repairableResults()))
        self.fixAll.setText("Fix All (%s)" % len(names))
        self.fixAll.setToolTip("Repair these checks and validate again:\n" + "\n".join(names) if names else
                               "No failed checks with repair actions.")
        self.fixAll.setEnabled(bool(names) and not self.timer.isActive() and
                               self.runner.report.complete and not self.runner.report.cancelled)

    def fixAllChecks(self):
        repairs = self.repairableResults()
        if not repairs or self.timer.isActive():
            return
        self.proceed.setEnabled(False)
        self.fixAll.setEnabled(False)
        self.core.sanities.lastReport = None
        for result, action in repairs:
            if not self.core.sanities.executeFix(self.runner.registry, self.context, result, action.id):
                break
        self.start()

    def showDetails(self, item, previous=None):
        self.action.clear()
        selected = self.results.selectedItems()
        multiple = len(selected) > 1
        result = item.data(0, Qt.UserRole) if item and not multiple else None
        if multiple:
            self.details.setHtml(
                "<h3>%s checks selected</h3><p>Select a single check to view its details.</p>" % len(selected))
        elif result is None:
            self.details.clear()
        else:
            color = {"passed": "#46b881", "failed": "#e56767", "error": "#e56767"}.get(result.status, "#8a96a3")
            sections = ['<p style="color:%s">Status: %s</p>' %
                        (color, html.escape("Not run" if result.status == "pending" else result.status.title())),
                        "<h3>%s</h3>" % html.escape(item.text(1)),
                        "<p>%s</p>" % html.escape(result.message).replace("\n", "<br>")]
            for label, value in (("Target", result.instance_label or str(result.instance or "")), ("Source", result.source)):
                if value:
                    sections.append("<p><b>%s:</b><br>%s</p>" % (label, html.escape(value)))
            if result.details is not None:
                details = result.details if isinstance(result.details, str) else json.dumps(result.details, indent=2, default=str)
                if details:
                    sections.append("<h4>Details</h4><pre>%s</pre>" % html.escape(details))
            self.details.setHtml("".join(sections))
        validator = self.runner.registry.validators.get(result.validator_id) if result and self.runner else None
        if validator:
            for action in validator.actions:
                if action.id in result.actions:
                    self.action.addItem(action.label, action.id)
        self.repair.setEnabled(bool(result and result.status == "failed" and self.action.count() > 0 and
                                    not self.timer.isActive() and not self.runner.report.cancelled))
        self.reveal.setEnabled(bool(result and self.revealPath(result)))
        self.select.setEnabled(bool(result and result.instance is not None and
                                    hasattr(self.core.appPlugin, "selectSanityCheckObjects")))
        self.updateDetailActions()

    def updateDetailActions(self):
        for button in (self.repair, self.reveal, self.select):
            button.setVisible(button.isEnabled())
        self.action.setEnabled(self.repair.isEnabled())
        self.action.setVisible(self.repair.isEnabled())

    def revealPath(self, result):
        if isinstance(result.instance, str) and os.path.isabs(result.instance):
            return result.instance
        if isinstance(result.source, str) and os.path.isabs(result.source) and result.source.lower().endswith(".py"):
            return result.source
        return ""

    def createResultsMenu(self, items):
        menu = QMenu(self)
        if not items:
            return menu
        idle = not self.timer.isActive()
        check_ids = {item.data(0, Qt.UserRole).validator_id for item in items
                     if item.data(0, Qt.UserRole).validator_id}
        rerun = menu.addAction(self.rerun.icon(), "Rerun Selected Checks")
        rerun.setEnabled(idle and bool(check_ids))
        rerun.triggered.connect(lambda: self.start(check_ids))
        if len(items) == 1:
            item = items[0]
            result = item.data(0, Qt.UserRole)
            validator = self.runner.registry.validators.get(result.validator_id)
            if validator and result.status == "failed":
                for action in validator.actions:
                    if action.id in result.actions:
                        entry = menu.addAction(self.repair.icon(), "Run Action: " + action.label)
                        entry.setEnabled(idle and self.context is not None and not self.runner.report.cancelled)
                        entry.triggered.connect(lambda checked=False, action_id=action.id, row=item:
                                                self.runItemAction(row, action_id))
            path = self.revealPath(result)
            if path:
                reveal = menu.addAction(self.reveal.icon(), "Open in File Explorer")
                reveal.triggered.connect(lambda: self.core.openFolder(path))
        return menu

    def resultsRightClicked(self, pos):
        item = self.results.itemAt(pos)
        if item and not item.isSelected():
            self.results.setCurrentItem(item)
        menu = self.createResultsMenu(self.results.selectedItems() if item else [])
        if not menu.isEmpty():
            menu.exec_(self.results.viewport().mapToGlobal(pos))

    def runItemAction(self, item, action_id):
        if self.timer.isActive() or self.context is None:
            return
        result = item.data(0, Qt.UserRole)
        self.proceed.setEnabled(False)
        self.core.sanities.lastReport = None
        self.core.sanities.executeFix(self.runner.registry, self.context, result, action_id)
        self.start()

    def runAction(self):
        item = self.results.currentItem()
        if not item:
            return
        self.runItemAction(item, self.action.currentData())

    def revealFile(self):
        item = self.results.currentItem()
        if item:
            path = self.revealPath(item.data(0, Qt.UserRole))
            if path:
                self.core.openFolder(path)

    def selectObject(self):
        item = self.results.currentItem()
        if item:
            try:
                self.core.appPlugin.selectSanityCheckObjects(
                    self.context, [item.data(0, Qt.UserRole).instance])
            except Exception as error:
                self.core.popup("Unable to select validation target:\n%s" % error)

    def reject(self):
        if self.context and self.timer.isActive():
            self.context.cancelled = True
            self.runner.report.cancelled = True
            self.core.sanities.lastReport = self.runner.report
        self.timer.stop()
        if self.iterator:
            self.iterator.close()
        super(SanityValidationDialog, self).reject()

    def accept(self):
        if self.context and self.runner.report.can_continue(self.context.settings):
            if (self.core.prismIni != self.projectConfig
                    or self.core.getCurrentFileName() != self.context.scene.get("path")):
                self.core.popup("The project or scene changed. Run validation again before continuing.")
                self.start()
                return
            super(SanityValidationDialog, self).accept()


class CreateProject(QDialog, CreateProject_ui.Ui_dlg_createProject):
    """Dialog for creating new Prism projects.
    
    This dialog guides users through creating a new Prism project,
    including setting the project name, path, structure, and initial
    settings. It supports loading settings from presets or existing projects.
    
    Attributes:
        core: PrismCore instance
        prevName (str): Previous project name for path auto-completion
        projectSettings (Dict): Current project settings
        enforcedSettings (Optional[Dict]): Settings that cannot be changed
        enableCleanup (bool): Whether cleanup is enabled
        background (QPixmap): Background image for dialog
    """

    def __init__(
        self,
        core: Any,
        name: Optional[str] = None,
        path: Optional[str] = None,
        settings: Optional[Dict] = None,
        enforcedSettings: Optional[Dict] = None
    ) -> None:
        """Initialize CreateProject dialog.
        
        Args:
            core: PrismCore instance
            name: Initial project name. Defaults to None.
            path: Initial project path. Defaults to None.
            settings: Initial project settings. Defaults to None.
            enforcedSettings: Settings that cannot be changed. Defaults to None.
        """
        QDialog.__init__(self)
        self.core = core
        self.prevName = ""
        self.projectSettings = {}
        self.projectStructure = {}
        self.enforcedSettings = enforcedSettings
        if self.core.uiAvailable:
            self.loadLayout()
            if name:
                self.e_name.setText(name)

            if path:
                self.e_path.setText(path)

            if settings:
                self.settingsApplied(settings)
            elif enforcedSettings:
                self.settingsApplied(None)

        self.enableCleanup = True
        self.core.callback(
            name="onCreateProjectOpen",
            args=[self],
        )
        path = os.path.join(self.core.prismRoot, "Scripts", "UserInterfacesPrism", "background.png")
        self.background = QPixmap(path)

    def paintEvent(self, event: QPaintEvent) -> None:
        """Paint the transparent background image.
        
        Args:
            event: Paint event.
        """
        pixmap = self.core.media.scalePixmap(self.background, self.width(), self.height(), fitIntoBounds=False)
        painter = QPainter(self)
        painter.setOpacity(0.3)
        painter.drawPixmap(0, 0, pixmap)

    @err_catcher(name=__name__)
    def loadLayout(self) -> None:
        """Initialize and setup the dialog UI layout.
        
        Creates all widgets, sets up layouts, loads icons, and prepares the dialog.
        """
        self.setupUi(self)
        self.core.parentWindow(self)
        self.sw_project.setStyleSheet("QStackedWidget { background-color: transparent;}")
        self.w_settings = QWidget()
        self.lo_settings = QHBoxLayout(self.w_settings)
        self.lo_settings.setContentsMargins(0, 0, 0, 0)

        self.l_settings = QLabel("Settings:")
        self.cb_settings = QComboBox()
        self.cb_settings.addItems(["Default", "From Preset", "From Project"])
        self.cb_settings.currentIndexChanged.connect(self.onSettingsSourceChanged)
        self.lo_settings.addStretch()
        self.lo_settings.addWidget(self.cb_settings)
        self.lo_settings.addWidget(self.b_reload)

        self.w_start.layout().addWidget(self.l_settings, 2, 0)
        self.w_start.layout().addWidget(self.w_settings, 2, 1)

        self.l_projectSettings = QLabel("Project Settings:")
        self.e_projectSettings = QLineEdit()
        self.e_projectSettings.setText(getattr(self.core, "projectPath", ""))
        self.b_projectSettings = QToolButton()
        iconPath = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "browse.png"
        )
        icon = self.core.media.getColoredIcon(iconPath)
        self.b_projectSettings.setIcon(icon)

        self.w_start.layout().addWidget(self.l_projectSettings, 4, 0)
        self.w_start.layout().addWidget(self.e_projectSettings, 4, 1)
        self.w_start.layout().addWidget(self.b_projectSettings, 4, 2)

        getattr(self.core.appPlugin, "createProject_startup", lambda x: None)(self)

        nameTT = "The name of the new project.\nThe project name will be visible at different locations in the Prism user interface."
        self.l_name.setToolTip(nameTT)
        self.e_name.setToolTip(nameTT)
        pathTT = "This is the directory, where the project will be saved.\nThis folder should be empty or should not exist.\nThe project name will NOT be appended automatically to this path."
        self.l_path.setToolTip(pathTT)
        self.e_path.setToolTip(pathTT)
        self.b_browse.setToolTip("Select a folder on the current PC")
        self.tw_structure.setToolTip("Rightclick to add, remove or rename folders")

        self.connectEvents()
        self.e_name.setFocus()

        iconPath = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "browse.png"
        )
        icon = self.core.media.getColoredIcon(iconPath)
        self.b_browse.setIcon(icon)

        imgFile = os.path.join(
            self.core.prismRoot,
            "Presets/Projects/Default/00_Pipeline/Fallbacks/noFileBig.jpg",
        )
        pmap = self.core.media.getPixmapFromPath(imgFile)
        if pmap:
            self.l_preview.setMinimumSize(pmap.width(), pmap.height())
            self.l_preview.setPixmap(pmap)

        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "refresh.png"
        )
        icon = self.core.media.getColoredIcon(path)
        self.b_reload.setIcon(icon)
        self.b_reload.setToolTip("Restore Settings")

        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "add.png"
        )
        icon = self.core.media.getColoredIcon(path)
        self.b_addPreset.setIcon(icon)
        self.b_addPreset.setToolTip("Create new preset from current settings")

        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "configure.png"
        )
        icon = self.core.media.getColoredIcon(path)
        self.b_managePresets.setIcon(icon)
        self.b_managePresets.setToolTip("Manage Presets")

        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "arrow_right.png"
        )
        icon = self.core.media.getColoredIcon(path)
        self.b_next.setIcon(icon)

        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "arrow_left.png"
        )
        icon = self.core.media.getColoredIcon(path)
        self.b_back.setIcon(icon)

        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "create.png"
        )
        icon = self.core.media.getColoredIcon(path)
        self.b_create.setIcon(icon)

        if self.sw_project.currentIndex() == 0:
            self.b_back.setVisible(False)

        presets = self.core.projects.getPresets()
        self.cb_preset.addItems([p["name"] for p in presets])
        self.reloadSettings()

        self.tw_structure.setHeaderLabel("Folder Structure")

        # self.lo_summary = QVBoxLayout()
        # self.w_summary.setLayout(self.lo_summary)

        self.w_complete = QWidget()
        self.lo_complete = QVBoxLayout(self.w_complete)
        self.l_complete = QLabel("Project <b>%s</b> was created successfully!")
        self.l_complete.setAlignment(Qt.AlignCenter)
        self.l_completeIcon = QLabel()
        headerPath = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "check.png"
        )
        icon = self.core.media.getColoredIcon(headerPath, r=29, g=191, b=106, force=True)
        self.l_completeIcon.setPixmap(icon.pixmap(60, 60))
        self.l_completeIcon.setAlignment(Qt.AlignCenter)
        self.w_completeButtons = QWidget()
        self.lo_completeButtons = QHBoxLayout(self.w_completeButtons)
        self.b_completeBrowser = QPushButton("Open Project Browser")
        self.b_completeBrowser.clicked.connect(self.core.projectBrowser)
        self.b_completeBrowser.clicked.connect(self.accept)
        self.b_completeExplorer = QPushButton("Open in Explorer")
        self.b_completeExplorer.clicked.connect(lambda: self.core.openFolder(self.core.projectPath))
        self.b_completeExplorer.clicked.connect(self.accept)
        self.lo_completeButtons.addStretch()
        self.lo_completeButtons.addWidget(self.b_completeBrowser)
        self.lo_completeButtons.addWidget(self.b_completeExplorer)
        self.lo_completeButtons.addStretch()
        self.lo_complete.addWidget(self.l_complete)
        self.lo_complete.addWidget(self.l_completeIcon)
        self.lo_complete.addWidget(self.w_completeButtons)
        self.scrollArea.widget().layout().addWidget(self.w_complete)
        self.w_complete.setHidden(True)
        self.onSettingsSourceChanged()

    @err_catcher(name=__name__)
    def enterEvent(self, event: QEvent) -> None:
        """Restore cursor when mouse enters the widget.
        
        Args:
            event: Enter event.
        """
        QApplication.restoreOverrideCursor()

    @err_catcher(name=__name__)
    def connectEvents(self) -> None:
        """Connect all widget signals to their handler slots."""
        self.b_browse.clicked.connect(self.browse)
        self.e_name.textEdited.connect(self.nameChanged)
        self.e_path.textEdited.connect(lambda x: self.validateText(x, self.e_path))

        self.l_preview.mouseDoubleClickEvent = lambda x: self.browsePreview()
        self.l_preview.mousePressEvent = self.rclPreview
        self.l_preview.customContextMenuRequested.connect(self.rclPreview)

        self.tw_structure.mousePrEvent = self.tw_structure.mousePressEvent
        self.tw_structure.mousePressEvent = lambda x: self.mouseClickEvent(x)
        self.tw_structure.mouseClickEvent = self.tw_structure.mouseReleaseEvent
        self.tw_structure.mouseReleaseEvent = lambda x: self.mouseClickEvent(x)
        self.tw_structure.customContextMenuRequested.connect(self.rclTree)

        self.b_create.clicked.connect(self.createClicked)

        self.cb_settings.activated.connect(lambda x: self.reloadSettings())
        self.e_projectSettings.editingFinished.connect(self.reloadSettings)

        self.b_back.clicked.connect(self.backClicked)
        self.b_next.clicked.connect(self.nextClicked)
        self.cb_preset.activated.connect(lambda x: self.reloadSettings())
        self.b_settings.clicked.connect(self.customizeSettings)
        self.b_reload.clicked.connect(self.reloadSettings)
        self.b_addPreset.clicked.connect(self.createPresetDlg)
        self.b_managePresets.clicked.connect(self.managePresets)
        self.b_projectSettings.clicked.connect(self.browseProjectSettings)

    @err_catcher(name=__name__)
    def nameChanged(self, name: str) -> None:
        """Handle project name changes and auto-update path.
        
        Args:
            name: New project name.
        """
        self.validateText(name, self.e_name)
        name = self.e_name.text()
        path = self.e_path.text()
        if path:
            if not name or not path.endswith(name):
                base = os.path.basename(path)
                if base == self.prevName:
                    path = os.path.dirname(path)

                path = os.path.join(path, name)
                self.e_path.setText(path)

        self.prevName = name

    @err_catcher(name=__name__)
    def mouseClickEvent(self, event: QMouseEvent) -> None:
        """Handle mouse clicks on structure tree to allow deselection.
        
        Args:
            event: Mouse event.
        """
        if event.type() == QEvent.MouseButtonRelease:
            if event.button() == Qt.LeftButton:
                index = self.tw_structure.indexAt(event.pos())
                if not index.data():
                    self.tw_structure.setCurrentIndex(
                        self.tw_structure.model().createIndex(-1, 0)
                    )
                self.tw_structure.mouseClickEvent(event)

        else:
            self.tw_structure.mousePrEvent(event)

    @err_catcher(name=__name__)
    def rclPreview(self, pos: Optional[QPoint] = None) -> None:
        """Show context menu for preview image.
        
        Args:
            pos: Optional menu position.
        """
        rcmenu = QMenu(self)

        exp = QAction("Browse...", self)
        exp.triggered.connect(self.browsePreview)
        rcmenu.addAction(exp)

        copAct = QAction("Capture image", self)
        copAct.triggered.connect(self.capturePreview)
        rcmenu.addAction(copAct)
        clipAct = QAction("Paste image from clipboard", self)
        clipAct.triggered.connect(self.pastePreviewFromClipboard)
        rcmenu.addAction(clipAct)

        rcmenu.exec_(QCursor.pos())

    @err_catcher(name=__name__)
    def capturePreview(self) -> None:
        """Capture screen area as project preview image.
        
        Shows screen capture tool, scales captured image to preview size,
        and displays it in the preview label.
        """
        from PrismUtils import ScreenShot

        previewImg = ScreenShot.grabScreenArea(self.core)

        if previewImg:
            previewImg = self.core.media.scalePixmap(
                previewImg,
                self.l_preview.geometry().width(),
                self.l_preview.geometry().height(),
            )
            self.previewMap = previewImg
            self.l_preview.setPixmap(self.previewMap)

    @err_catcher(name=__name__)
    def pastePreviewFromClipboard(self) -> None:
        """Paste an image from clipboard as the project preview."""
        pmap = self.core.media.getPixmapFromClipboard()
        if not pmap:
            self.core.popup("No image in clipboard.")
            return

        pmap = self.core.media.scalePixmap(
            pmap, self.l_preview.geometry().width(), self.l_preview.geometry().height()
        )
        self.previewMap = pmap
        self.l_preview.setPixmap(self.previewMap)

    @err_catcher(name=__name__)
    def browsePreview(self) -> None:
        """Browse for an image file to use as project preview."""
        formats = "Image File (*.jpg *.png *.exr)"

        imgPath = QFileDialog.getOpenFileName(
            self, "Select Project Image", self.core.prismRoot, formats
        )[0]

        if not imgPath:
            return

        curGeo = self.l_preview.geometry()
        if os.path.splitext(imgPath)[1] == ".exr":
            pmsmall = self.core.media.getPixmapFromExrPath(
                imgPath, width=curGeo.width(), height=curGeo.height()
            )
        else:
            pm = self.core.media.getPixmapFromPath(imgPath)
            if not pm or pm.width() == 0:
                warnStr = "Cannot read image: %s" % imgPath
                self.core.popup(warnStr, parent=self)
                return

            pmsmall = self.core.media.scalePixmap(pm, curGeo.width(), curGeo.height())

        self.previewMap = pmsmall
        self.l_preview.setPixmap(self.previewMap)

    @err_catcher(name=__name__)
    def onSettingsSourceChanged(self, idx: Optional[int] = None) -> None:
        """Handle settings source selection change.
        
        Shows/hides preset or project settings widgets based on source selection.
        
        Args:
            idx: Combobox index (optional)
        """
        source = self.cb_settings.currentText()
        self.l_preset.setHidden(source != "From Preset")
        self.w_preset.setHidden(source != "From Preset")
        self.l_placeholder.setHidden(True)
        self.l_projectSettings.setHidden(source != "From Project")
        self.e_projectSettings.setHidden(source != "From Project")
        self.b_projectSettings.setHidden(source != "From Project")

    @err_catcher(name=__name__)
    def reloadSettings(self) -> None:
        """Reload project settings from selected source.
        
        Loads settings from preset, existing project, or defaults.
        """
        source = self.cb_settings.currentText()
        self.settingsApplied(None)
        if source == "From Preset":
            name = self.cb_preset.currentText()
            self.settingsApplied(self.core.projects.getDefaultProjectSettings())
            preset = self.core.projects.getPreset(name)
            if preset:
                self.core.configs.updateNestedDicts(self.projectSettings, preset["settings"])
                self.projectStructure = self.core.projects.getFolderStructureFromPath(preset["path"])

        elif source == "From Project":
            path = self.e_projectSettings.text()
            if path and os.path.isdir(path):
                configPath = self.core.configs.getProjectConfigPath(path)
                if os.path.exists(configPath):
                    settings = self.core.getConfig(configPath=configPath)
                    self.settingsApplied(self.core.projects.getDefaultProjectSettings())
                    self.core.configs.updateNestedDicts(self.projectSettings, settings)
                    self.projectStructure = self.core.projects.getFolderStructureFromPath(path, simple=True)

        if source == "Default" or not self.projectSettings:
            self.settingsApplied(self.core.projects.getDefaultProjectSettings())
            preset = self.core.projects.getPreset("Default")
            if not preset:
                msg = "Default project preset not found. Please reinstall Prism."
                self.core.popup(msg)
                return

            self.projectStructure = self.core.projects.getFolderStructureFromPath(preset["path"])

        self.refreshStructureTree()
        self.core.callback(
            name="onProjectCreationSettingsReloaded",
            args=[self.projectSettings]
        )
        self.settingsApplied(self.projectSettings)

    @err_catcher(name=__name__)
    def createPresetDlg(self) -> None:
        """Show dialog to create new preset from current settings."""
        self.presetItem = PrismWidgets.CreateItem(
            core=self.core, allowChars=["_"], showType=False
        )
        self.core.parentWindow(self.presetItem, parent=self)
        self.presetItem.e_item.setFocus()
        self.presetItem.setWindowTitle("Create Preset")
        self.presetItem.l_item.setText("Preset Name:")
        self.presetItem.accepted.connect(self.createPresetFromCurrent)
        self.presetItem.show()

    @err_catcher(name=__name__)
    def createPresetFromCurrent(self) -> None:
        """Create a new preset with current settings and structure."""
        name = self.presetItem.e_item.text()
        settings = self.projectSettings
        structure = self.getStructureFromTree()
        text = "Creating preset. Please Wait..."
        with self.core.waitPopup(self.core, text):
            result = self.core.projects.createPresetFromSettings(
                name, settings, structure
            )

        if result:
            self.refreshPresets()
            msg = 'Created project preset "%s" successfully.' % name
            self.core.popup(msg, severity="info")

    @err_catcher(name=__name__)
    def rclTree(self, pos: Any) -> None:
        """Show right-click context menu for tree.
        
        Args:
            pos: Mouse position
        """
        rcmenu = QMenu(self)

        curItem = self.tw_structure.itemAt(pos)
        act_add = QAction("Add Folder...", self)
        act_add.triggered.connect(lambda: self.addFolderDlg(curItem))
        rcmenu.addAction(act_add)

        if curItem:
            act_rename = QAction("Rename...", self)
            act_rename.triggered.connect(lambda: self.renameItemDlg(curItem))
            rcmenu.addAction(act_rename)

            act_remove = QAction("Remove", self)
            act_remove.triggered.connect(lambda: self.removeItem(curItem))
            rcmenu.addAction(act_remove)

        rcmenu.exec_(QCursor.pos())

    @err_catcher(name=__name__)
    def addFolderDlg(self, parent: Any) -> None:
        """Show dialog to add folder to project structure.
        
        Args:
            parent: Parent tree item to add folder to
        """
        self.folderItem = PrismWidgets.CreateItem(
            core=self.core, allowChars=["_"], showType=False
        )
        self.core.parentWindow(self.folderItem, parent=self)
        self.folderItem.e_item.setFocus()
        self.folderItem.setWindowTitle("Add Folder")
        self.folderItem.l_item.setText("Folder Name:")
        self.folderItem.accepted.connect(lambda: self.addFolderToItem(parent))
        self.folderItem.show()

    @err_catcher(name=__name__)
    def addFolderToItem(self, parent: Any) -> None:
        """Add folder to project structure tree.
        
        Args:
            parent: Parent tree item
        """
        name = self.folderItem.e_item.text()
        entity = {"name": name, "children": []}
        item = self.addItemToTree(entity, parent)
        if parent:
            parent.setExpanded(True)

        self.tw_structure.setCurrentItem(item)

    @err_catcher(name=__name__)
    def renameItemDlg(self, parent: Any) -> None:
        """Show dialog to rename folder in project structure.
        
        Args:
            parent: Tree item to rename
        """
        self.rnItem = PrismWidgets.CreateItem(
            core=self.core, allowChars=["_"], showType=False
        )
        self.core.parentWindow(self.rnItem, parent=self)
        self.rnItem.e_item.setFocus()
        self.rnItem.setWindowTitle("Rename")
        self.rnItem.l_item.setText("New Name:")
        self.rnItem.buttonBox.buttons()[0].setText("Rename")
        self.rnItem.e_item.setText(parent.text(0))
        self.rnItem.e_item.selectAll()
        self.rnItem.enableOk(self.rnItem.e_item)
        self.rnItem.accepted.connect(lambda: self.renameItem(parent))
        self.rnItem.show()

    @err_catcher(name=__name__)
    def renameItem(self, item: Any) -> None:
        """Apply renamed text to tree item.
        
        Args:
            item: Tree widget item to rename
        """
        name = self.rnItem.e_item.text()
        item.setText(0, name)

    @err_catcher(name=__name__)
    def removeItem(self, item: Any) -> None:
        """Remove folder from project structure tree.
        
        Args:
            item: Tree item to remove
        """
        if item.parent():
            idx = item.parent().indexOfChild(item)
            item.parent().takeChild(idx)
        else:
            idx = self.tw_structure.indexOfTopLevelItem(item)
            self.tw_structure.takeTopLevelItem(idx)

    @err_catcher(name=__name__)
    def getStructureFromTree(self) -> Dict[str, Any]:
        """Extract project folder structure from tree widget.
        
        Returns:
            Dictionary with 'name' and 'children' keys representing folder hierarchy
        """
        rootEntity = {
            "name": "root",
            "children": [],
        }

        for topIdx in range(self.tw_structure.topLevelItemCount()):
            item = self.tw_structure.topLevelItem(topIdx)
            data = self.getStructureFromTreeItem(item)
            rootEntity["children"].append(data)

        return rootEntity

    @err_catcher(name=__name__)
    def getStructureFromTreeItem(self, item: Any) -> Dict[str, Any]:
        """Recursively extract folder structure from tree item.
        
        Args:
            item: Tree widget item
            
        Returns:
            Dictionary with folder name and children
        """
        entity = item.data(0, Qt.UserRole)
        entity["name"] = item.text(0)
        if "children" in entity:
            entity["children"] = []
            for idx in range(item.childCount()):
                childItem = item.child(idx)
                data = self.getStructureFromTreeItem(childItem)
                entity["children"].append(data)

        return entity

    @err_catcher(name=__name__)
    def customizeSettings(self) -> None:
        """Open project settings dialog for customization.
        
        Populates settings with project name/path and opens settings editor.
        """
        if "globals" not in self.projectSettings:
            self.projectSettings["globals"] = {}

        self.projectSettings["globals"]["project_name"] = self.getProjectName()
        self.projectSettings["globals"]["project_path"] = self.getProjectPath()
        self.dlg_settings = self.core.projects.openProjectSettings(
            projectData=self.projectSettings
        )
        self.dlg_settings.signalSaved.connect(self.settingsApplied)

    @err_catcher(name=__name__)
    def settingsApplied(self, settings: Optional[Dict] = None) -> None:
        """Apply project settings from dialog.
        
        Args:
            settings: Project settings dictionary (optional)
        """
        if settings:
            settings = copy.deepcopy(settings)

        self.projectSettings = settings or {}
        if self.enforcedSettings:
            self.projectSettings.update(copy.deepcopy(self.enforcedSettings))

    @err_catcher(name=__name__)
    def getProjectName(self) -> str:
        """Get project name from input field.
        
        Returns:
            Project name string
        """
        return self.e_name.text()

    @err_catcher(name=__name__)
    def getProjectPath(self) -> str:
        """Get project path from input field.
        
        Returns:
            Project path string
        """
        return self.e_path.text()

    @err_catcher(name=__name__)
    def managePresets(self) -> None:
        """Open preset management dialog."""
        self.dlg_managePresets = ManagePresets(self)
        self.core.parentWindow(self.dlg_managePresets, parent=self)
        self.dlg_managePresets.signalPresetsChanged.connect(self.refreshPresets)
        self.dlg_managePresets.show()

    @err_catcher(name=__name__)
    def refreshPresets(self) -> None:
        """Refresh preset dropdown with available presets.
        
        Reloads preset list and attempts to restore previous selection.
        """
        self.cb_preset.blockSignals(True)
        cur = self.cb_preset.currentText()

        self.cb_preset.clear()
        presets = self.core.projects.getPresets()
        self.cb_preset.addItems([p["name"] for p in presets])
        idx = self.cb_preset.findText(cur)
        if idx != -1:
            self.cb_preset.setCurrentIndex(idx)
        else:
            self.reloadSettings()

        self.cb_preset.blockSignals(False)

    @err_catcher(name=__name__)
    def refreshStructureTree(self) -> None:
        """Refresh project structure tree widget.
        
        Clears tree and repopulates with folder structure.
        """
        self.tw_structure.clear()
        for entity in self.projectStructure["children"]:
            self.addItemToTree(entity)

    @err_catcher(name=__name__)
    def addItemToTree(self, entity: Dict[str, Any], parent: Optional[Any] = None) -> Any:
        """Add folder entity to structure tree.
        
        Args:
            entity: Entity dictionary with 'name' and optional 'children'
            parent: Parent tree item (optional)
            
        Returns:
            Created QTreeWidgetItem
        """
        item = QTreeWidgetItem([entity["name"]])
        item.setData(0, Qt.UserRole, entity)
        if parent:
            parent.addChild(item)
        else:
            self.tw_structure.addTopLevelItem(item)

        if "children" in entity:
            iconPath = os.path.join(
                self.core.prismRoot, "Scripts", "UserInterfacesPrism", "folder.png"
            )
            icon = self.core.media.getColoredIcon(iconPath)
            item.setIcon(0, icon)
            for child in entity["children"]:
                self.addItemToTree(child, parent=item)

        return item

    @err_catcher(name=__name__)
    def validateText(self, origText: str, pathUi: QLineEdit) -> None:
        """Validate text input with allowed characters.
        
        Args:
            origText: Original text value
            pathUi: Line edit widget to validate
        """
        if pathUi == self.e_name:
            allowChars = ["_", " "]
        else:
            allowChars = ["/", "\\", "_", " ", ":"]

        self.core.validateLineEdit(pathUi, allowChars=allowChars)

    @err_catcher(name=__name__)
    def browse(self) -> None:
        """Browse for project folder location."""
        startpath = self.getProjectPath()
        if not startpath or not os.path.exists(startpath):
            startpath = self.core.prismRoot

        path = QFileDialog.getExistingDirectory(
            self.core.messageParent, "Select project folder", startpath
        )
        if path:
            path = os.path.normpath(path)
            name = self.e_name.text()
            if not path.endswith(name):
                path = os.path.join(path, name)

            self.e_path.setText(path)
            self.validateText(path, self.e_path)

    @err_catcher(name=__name__)
    def browseProjectSettings(self) -> None:
        """Browse for existing project to load settings from."""
        startpath = getattr(self.core, "projectPath", "")
        if not startpath or not os.path.exists(startpath):
            startpath = self.getProjectPath()
            if not startpath or not os.path.exists(startpath):
                startpath = self.core.prismRoot

        path = QFileDialog.getExistingDirectory(
            self.core.messageParent, "Select existing project folder", startpath
        )
        if path:
            if os.path.basename(path) == "00_Pipeline":
                path = os.path.dirname(path)

            self.e_projectSettings.setText(path)
            self.validateText(path, self.e_projectSettings)
            self.reloadSettings()

    @err_catcher(name=__name__)
    def createClicked(self) -> None:
        """Handle Create button click.
        
        Validates inputs, creates project, and shows completion message.
        """
        result = self.runSanityChecks()
        if result:
            msg = "\n".join(result)
            self.core.popup(msg)
            return

        prjName = self.getProjectName()
        prjPath = self.getProjectPath()

        if "globals" not in self.projectSettings:
            self.projectSettings["globals"] = {}

        self.projectSettings["globals"]["project_name"] = prjName
        if "project_path" in self.projectSettings["globals"]:
            del self.projectSettings["globals"]["project_path"]

        preset = self.cb_preset.currentText()
        pmap = self.l_preview.pixmap()
        structure = self.getStructureFromTree()
        result = self.core.projects.createProject(
            name=prjName,
            path=prjPath,
            settings=self.projectSettings,
            preset=preset,
            image=pmap,
            structure=structure,
        )

        if result:
            self.core.callback(
                name="onCreateProjectWindowCompleted",
                args=[self, result],
            )

            result = self.core.changeProject(result)
            if not result:
                return

            self.sw_project.setHidden(True)
            self.w_footer.setHidden(True)
            self.l_complete.setText("Project <b>%s</b> was created successfully!" % prjName)
            self.w_complete.setHidden(False)

            # self.pc = ProjectCreated(
            #     prjName, core=self.core, basepath=prjPath
            # )
            # self.pc.exec_()
            # self.close()

    @err_catcher(name=__name__)
    def backClicked(self) -> None:
        """Handle Back button click to previous page."""
        curIdx = self.sw_project.currentIndex()
        if curIdx == 0:
            return

        self.sw_project.setCurrentIndex(curIdx - 1)
        self.b_next.setVisible(True)
        self.horizontalLayout_3.itemAt(self.horizontalLayout_3.count() - 1).changeSize(
            0, 0
        )
        self.horizontalLayout_3.invalidate()
        if self.sw_project.currentIndex() == 0:
            self.b_back.setVisible(False)

    @err_catcher(name=__name__)
    def nextClicked(self) -> None:
        """Handle Next button click to next page."""
        curIdx = self.sw_project.currentIndex()
        if curIdx == (self.sw_project.count() - 1):
            return

        self.sw_project.setCurrentIndex(curIdx + 1)
        self.b_back.setVisible(True)
        if self.sw_project.currentIndex() == (self.sw_project.count() - 1):
            self.b_next.setVisible(False)

    @err_catcher(name=__name__)
    def runSanityChecks(self) -> List[str]:
        """Validate project inputs before creation.
        
        Returns:
            List of error messages (empty if valid)
        """
        result = []
        prjName = self.getProjectName()
        if not prjName:
            result.append("The project name is invalid.")

        prjPath = self.getProjectPath()
        if not os.path.isabs(prjPath):
            result.append("The project path is invalid.")

        return result

    @err_catcher(name=__name__)
    def closeEvent(self, event: Any) -> None:
        """Handle dialog close event.
        
        Args:
            event: Qt close event
        """
        self.setParent(None)


class ManagePresets(QDialog):
    """Dialog for managing project presets.
    
    Allows users to add presets from existing projects, delete presets,
    and view available presets.
    
    Attributes:
        core: PrismCore instance
        signalPresetsChanged (Signal): Emitted when presets are changed
    """

    signalPresetsChanged = Signal()

    def __init__(self, parent: "CreateProject") -> None:
        """Initialize ManagePresets dialog.
        
        Args:
            parent: Parent CreateProject dialog.
        """
        super(ManagePresets, self).__init__()
        self.core = parent.core
        self.core.parentWindow(self, parent=parent)
        self.loadLayout()
        self.refreshPresets()
        self.connectEvents()

    @err_catcher(name=__name__)
    def loadLayout(self) -> None:
        """Setup the dialog UI layout and widgets."""
        self.setWindowTitle("Manage Project Presets")
        self.lo_main = QVBoxLayout()
        self.setLayout(self.lo_main)
        self.lw_presets = QListWidget()
        self.w_options = QWidget()
        self.lo_options = QHBoxLayout()
        self.w_options.setLayout(self.lo_options)
        self.b_addFolder = QToolButton()
        self.b_delete = QToolButton()
        self.bb_main = QDialogButtonBox()
        self.lo_options.addStretch()
        self.lo_options.addWidget(self.b_addFolder)
        self.lo_options.addWidget(self.b_delete)
        self.lo_main.addWidget(self.lw_presets)
        self.lo_main.addWidget(self.w_options)

        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "add.png"
        )
        icon = self.core.media.getColoredIcon(path)
        self.b_addFolder.setIcon(icon)
        self.b_addFolder.setToolTip("Create new preset from existing project")

        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "remove.png"
        )
        icon = self.core.media.getColoredIcon(path)
        self.b_delete.setIcon(icon)
        self.b_delete.setToolTip("Delete")

        self.lw_presets.setContextMenuPolicy(Qt.CustomContextMenu)

    @err_catcher(name=__name__)
    def connectEvents(self) -> None:
        """Connect widget signals to their handler slots."""
        self.b_addFolder.clicked.connect(self.addPresetFromFolder)
        self.b_delete.clicked.connect(self.deletePreset)
        self.lw_presets.customContextMenuRequested.connect(self.presetRightClicked)

    @err_catcher(name=__name__)
    def refreshPresets(self) -> None:
        """Reload and display all available presets in the list."""
        self.lw_presets.clear()
        presets = self.core.projects.getPresets()
        for preset in presets:
            item = QListWidgetItem(preset["name"])
            item.setData(Qt.UserRole, preset)
            item.setToolTip(preset["path"])
            self.lw_presets.addItem(item)

    @err_catcher(name=__name__)
    def addPresetFromFolder(self) -> None:
        """Browse for an existing project folder to create a preset from."""
        path = QFileDialog.getExistingDirectory(
            self.core.messageParent, "Select project folder"
        )
        if path:
            self.newItem = PrismWidgets.CreateItem(
                core=self.core, allowChars=["_"], showType=False
            )
            self.core.parentWindow(self.newItem)
            self.newItem.e_item.setFocus()
            self.newItem.setWindowTitle("Create Preset")
            self.newItem.l_item.setText("Preset Name:")
            self.newItem.accepted.connect(lambda: self.createPreset(path))
            self.newItem.show()

    @err_catcher(name=__name__)
    def createPreset(self, path: str) -> None:
        """Create a new project preset from the specified folder.
        
        Args:
            path: Path to the project folder to create preset from.
        """
        name = self.newItem.e_item.text()
        self.core.projects.createPresetFromFolder(name, path)
        self.signalPresetsChanged.emit()
        self.refreshPresets()

    @err_catcher(name=__name__)
    def deletePreset(self) -> None:
        """Delete the currently selected preset after user confirmation.
        
        The default preset cannot be deleted.
        """
        items = self.lw_presets.selectedItems()
        if not items:
            return

        item = items[0]
        name = item.text()
        if name == "Default":
            self.core.popup("Cannot delete the default project preset.")
            return

        result = self.core.popupQuestion(
            'Are you sure you want to delete the preset "%s"?' % name
        )
        if result == "Yes":
            path = item.data(Qt.UserRole)["path"]
            self.core.projects.deletePreset(path=path)
            self.signalPresetsChanged.emit()
            self.refreshPresets()

    @err_catcher(name=__name__)
    def presetRightClicked(self, pos: QPoint) -> None:
        """Show context menu for preset item.
        
        Args:
            pos: Position of the right-click.
        """
        item = self.lw_presets.itemAt(pos)
        if not item:
            return

        path = item.data(Qt.UserRole)["path"]

        rcmenu = QMenu(self)
        openex = QAction("Open in Explorer", self)
        openex.triggered.connect(lambda: self.core.openFolder(path))
        rcmenu.addAction(openex)

        copAct = QAction("Copy path", self)
        copAct.triggered.connect(lambda: self.core.copyToClipboard(path))
        rcmenu.addAction(copAct)

        rcmenu.exec_(QCursor.pos())


class ProjectCreated(QDialog):
    """Dialog shown after successful project creation.
    
    Provides options to open the project browser or explore the project folder.
    
    Attributes:
        core: PrismCore instance
        basepath (str): Base path of the created project
        prjname (str): Name of the created project
    """

    def __init__(self, prjname: str, core: Any, basepath: str) -> None:
        """Initialize ProjectCreated dialog.
        
        Args:
            prjname: Name of the created project.
            core: PrismCore instance.
            basepath: Base path of the created project.
        """
        QDialog.__init__(self)
        self.core = core
        self.basepath = basepath
        self.prjname = prjname
        self.loadLayout()
        self.connectEvents()

    @err_catcher(name=__name__)
    def loadLayout(self) -> None:
        """Setup the dialog UI layout and widgets with success message."""
        self.setWindowTitle("Project Created")
        self.lo_main = QVBoxLayout()
        self.lo_main.setSpacing(50)
        self.setLayout(self.lo_main)
        msg = "Project <b>%s</b> was created successfully!" % self.prjname
        self.l_success = QLabel(msg)
        self.l_icon = QLabel()
        headerPath = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "check.png"
        )
        icon = self.core.media.getColoredIcon(headerPath, r=29, g=191, b=106, force=True)
        self.l_icon.setPixmap(icon.pixmap(60, 60))
        self.l_icon.setAlignment(Qt.AlignCenter)
        self.w_buttons = QWidget()
        self.lo_buttons = QHBoxLayout(self.w_buttons)
        self.b_browser = QPushButton("Open Project Browser")
        self.b_explorer = QPushButton("Open in Explorer")
        self.lo_main.addWidget(self.l_success)
        self.lo_main.addWidget(self.l_icon)
        self.lo_buttons.addStretch()
        self.lo_buttons.addWidget(self.b_browser)
        self.lo_buttons.addWidget(self.b_explorer)
        self.lo_buttons.addStretch()
        self.lo_main.addWidget(self.w_buttons)
        self.core.parentWindow(self)
        self.setFocus()

    @err_catcher(name=__name__)
    def connectEvents(self) -> None:
        """Connect button signals to open project browser or explorer."""
        self.b_browser.clicked.connect(self.core.projectBrowser)
        self.b_browser.clicked.connect(self.accept)
        self.b_explorer.clicked.connect(lambda: self.core.openFolder(self.core.projectPath))


class SetProject(QDialog):
    """Frameless dialog wrapper for project selection.
    
    Provides a custom themed window with a close button for the
    SetProjectClass widget.
    
    Attributes:
        core: PrismCore instance
        openUi (str): UI to open after project selection
        projectsUi: SetProjectClass widget instance
        w_header: Draggable header widget
        b_close: Close button
    """

    def __init__(self, core: Any, openUi: str = "") -> None:
        """Initialize SetProject dialog.
        
        Args:
            core: PrismCore instance.
            openUi: UI to open after project selection. Defaults to "".
        """
        QDialog.__init__(self)
        self.core = core
        self.core.parentWindow(self)
        self.setWindowTitle("Set Project")

        self.openUi = openUi

        self.projectsUi = SetProjectClass(self.core, self, openUi)
        self.loadLayout()
        self.setFocus()

    @err_catcher(name=__name__)
    def loadLayout(self) -> None:
        """Setup the frameless dialog layout with header and close button."""
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.addWidget(self.projectsUi)

        self.setLayout(grid)

        self.w_header = DragWidget(self)
        self.w_header.setAttribute(Qt.WA_StyledBackground, True)
        self.w_header.setStyleSheet("DragWidget{ background-color: rgba(0, 0, 0, 30) }")
        self.w_header.setGeometry(0, 0, self.width(), 40)
        self.b_close = QToolButton(self)
        self.b_close.move((self.width() - self.b_close.geometry().width() - 10), 10)
        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "delete.png"
        )
        icon = self.core.media.getColoredIcon(path, force=True)
        self.b_close.setIcon(icon)
        self.b_close.clicked.connect(self.close)
        self.b_close.setIconSize(QSize(20, 20))
        self.b_close.setToolTip("Close")
        self.b_close.setMaximumWidth(20)
        self.b_close.setMaximumHeight(20)
        self.b_close.setStyleSheet(
            "QToolButton{padding: 0; margin: 0; border-width: 0px;background-color: transparent} QWidget:hover{border-width: 0px; background-color: rgba(255, 255, 255, 30)}"
        )

        #    self.resize(self.projectsUi.width(), self.projectsUi.height())
        if self.projectsUi.getProjects():
            self.resize(800, 900)
        else:
            self.resize(
                self.projectsUi.l_header.pixmap().width(),
                self.projectsUi.l_header.pixmap().height(),
            )

        self.setWindowFlags(
            self.windowFlags() ^ Qt.FramelessWindowHint
        )

    @err_catcher(name=__name__)
    def resizeEvent(self, event: QResizeEvent) -> None:
        """Reposition header and close button on window resize.
        
        Args:
            event: Resize event.
        """
        self.b_close.move((self.width() - self.b_close.geometry().width() - 10), 10)
        self.w_header.setGeometry(0, 0, self.width(), 40)


class SetProjectClass(QDialog):
    """Project selection interface with available projects display.
    
    Shows a grid of available projects with options to create new or
    open existing projects. Includes startup checkbox and settings access.
    
    Attributes:
        core: PrismCore instance
        pdialog: Parent SetProject dialog
        openUi (str): UI to open after project selection
        allowDeselect (bool): Whether projects can be deselected
        projectWidgets (List): List of project widget instances
        _projects: Cached list of available projects
        signalShowing (Signal): Emitted when dialog is shown
    """

    signalShowing = Signal()

    def __init__(self, core: Any, pdialog: "SetProject", openUi: str = "", refresh: bool = True) -> None:
        """Initialize SetProjectClass.
        
        Args:
            core: PrismCore instance.
            pdialog: Parent SetProject dialog.
            openUi: UI to open after project selection. Defaults to "".
            refresh: Whether to refresh UI on init. Defaults to True.
        """
        super(SetProjectClass, self).__init__()
        self.core = core
        self.pdialog = pdialog
        self.openUi = openUi
        self.allowDeselect = True

        self.loadLayout()
        self.connectEvents()
        if refresh:
            self.refreshUi()

        self.core.callback(name="onSetProjectStartup", args=[self])

    @err_catcher(name=__name__)
    def connectEvents(self) -> None:
        """Connect widget signals to their handler slots."""
        self.chb_startup.stateChanged.connect(self.startupChanged)

    @err_catcher(name=__name__)
    def enterEvent(self, event: QEvent) -> None:
        """Restore cursor when mouse enters the widget.
        
        Args:
            event: Enter event.
        """
        try:
            QApplication.restoreOverrideCursor()
        except:
            pass

    @err_catcher(name=__name__)
    def preCreate(self) -> None:
        """Choose a project type and restore the previous windows on cancellation."""
        def onSelected(dialog):
            browser = getattr(self.core, "pb", None)
            browser = browser if browser and browser.isVisible() else None
            settings = getattr(self.core, "ps", None)
            settings = settings if settings and settings.isVisible() else None
            if isinstance(dialog, QDialog) and dialog.isVisible():
                self._createProjectDialog = dialog
                self._createProjectBrowser = browser
                self._createProjectSettings = settings
                dialog.installEventFilter(self)
                self.pdialog.hide()
                if browser and browser is not self.pdialog:
                    browser.hide()
                if settings and settings is not self.pdialog and settings is not browser:
                    settings.hide()
            else:
                self.pdialog.close()
                if browser and browser is not self.pdialog:
                    browser.close()
                if settings and settings is not self.pdialog and settings is not browser:
                    settings.close()

        self.core.projects.showCreateProjectOptions(parent=self.pdialog, onSelected=onSelected)

    def eventFilter(self, watched: Any, event: QEvent) -> bool:
        if watched is getattr(self, "_createProjectDialog", None) and event.type() == QEvent.Hide:
            watched.removeEventFilter(self)
            nextDialog = getattr(watched, "nextDialog", None)
            if isinstance(nextDialog, QDialog) and nextDialog.isVisible():
                self._createProjectDialog = nextDialog
                nextDialog.installEventFilter(self)
                return super().eventFilter(watched, event)

            self._createProjectDialog = None
            browser = self._createProjectBrowser
            self._createProjectBrowser = None
            settings = self._createProjectSettings
            self._createProjectSettings = None
            completed = (not watched.w_complete.isHidden()) if hasattr(watched, "w_complete") else watched.result() == QDialog.Accepted
            if not completed:
                if browser and getattr(self.core, "pb", None) is browser and browser is not self.pdialog:
                    browser.show()
                if settings and getattr(self.core, "ps", None) is settings and settings is not self.pdialog and settings is not browser:
                    settings.show()

                self.pdialog.show()
                self.pdialog.raise_()
                self.pdialog.activateWindow()
            else:
                self.pdialog.close()
                if browser and getattr(self.core, "pb", None) is browser and browser is not self.pdialog:
                    browser.close()
                if settings and getattr(self.core, "ps", None) is settings and settings is not self.pdialog and settings is not browser:
                    settings.close()

        return super().eventFilter(watched, event)

    @err_catcher(name=__name__)
    def openProject(self, widget: Any) -> None:
        """Open the selected project.
        
        Args:
            widget: Project widget containing project data.
        """
        path = widget.data["configPath"]
        if path == self.core.prismIni:
            msg = "This project is already active."
            self.core.popup(msg, parent=self)
            return

        self.core.changeProject(path, self.openUi)

    @err_catcher(name=__name__)
    def getProjectWidgetClass(self) -> type:
        """Get the project widget class for displaying projects.
        
        Returns:
            Project widget class.
        """
        return self.core.projects.ProjectWidget

    @err_catcher(name=__name__)
    def loadLayout(self) -> None:
        """Setup the dialog UI layout with project grid and controls."""
        self.l_header = QLabel()
        headerPath = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "prism_title.png"
        )
        pmap = self.core.media.getPixmapFromPath(headerPath)
        pmap = self.core.media.scalePixmap(pmap, 800, 500)
        self.l_header.setPixmap(pmap)
        self.l_header.setAlignment(Qt.AlignTop)

        self.w_newProject = QWidget()
        self.w_newProjectV = QWidget()
        self.lo_newProjectV = QVBoxLayout()
        self.w_newProjectV.setLayout(self.lo_newProjectV)
        self.lo_newProject = QHBoxLayout()
        self.lo_newProject.setSpacing(20)
        self.w_newProject.setLayout(self.lo_newProject)
        self.w_projects = QWidget()
        self.lo_projects = QGridLayout()
        self.lo_projects.setSpacing(30)
        self.w_projects.setLayout(self.lo_projects)
        self.w_bottomWidgets = QWidget()
        self.lo_bottomWidgets = QHBoxLayout(self.w_bottomWidgets)
        self.chb_startup = QCheckBox("Open on startup")
        ssheet = self.chb_startup.styleSheet() + ";QCheckBox::indicator{border-width: 1px}"
        self.chb_startup.setStyleSheet(ssheet)
        self.b_settings = QToolButton()
        self.b_settings.setToolTip("Open Prism Settings...")
        self.b_settings.setStyleSheet(
            "QToolButton{padding: 0; margin: 0; border-width: 0px;background-color: transparent} QWidget:hover{border-width: 0px; background-color: rgba(255, 255, 255, 30)}"
        )
        self.b_settings.clicked.connect(self.core.prismSettings)
        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "configure.png"
        )
        icon = self.core.media.getColoredIcon(path, force=True)
        self.b_settings.setIcon(icon)
        self.lo_bottomWidgets.addWidget(self.chb_startup)
        self.lo_bottomWidgets.addStretch()
        self.lo_bottomWidgets.addWidget(self.b_settings)
        self.lo_main = QVBoxLayout()
        self.lo_main.setContentsMargins(0, 0, 0, 0)
        self.setLayout(self.lo_main)

        self.w_scrollParent = QWidget()
        self.lo_scrollParent = QHBoxLayout()
        self.sa_projects = QScrollArea()
        self.sa_projects.setWidgetResizable(True)
        self.sa_projects.setWidget(self.w_projects)
        self.w_scrollParent.setLayout(self.lo_scrollParent)
        self.lo_scrollParent.addWidget(self.sa_projects)
        self.lo_main.addWidget(self.l_header)
        self.lo_main.addWidget(self.w_scrollParent)

        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "create.png"
        )
        data = {"name": "Create New Project...", "icon": path}
        self.w_new = self.getProjectWidgetClass()(self, data)
        self.w_new.setMaximumHeight(100)
        self.w_new.setMinimumWidth(200)
        self.w_new.signalReleased.connect(lambda x: self.preCreate())
        self.w_new.signalReleased.connect(lambda x: x.deselect())

        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "browse.png"
        )
        data = {"name": "Open Existing Project...", "icon": path}
        self.w_open = self.getProjectWidgetClass()(self, data)
        self.w_open.setMaximumHeight(100)
        self.w_open.setMinimumWidth(200)
        self.w_open.signalReleased.connect(lambda x: self.core.projects.openProject(parent=self.pdialog))
        self.w_open.signalReleased.connect(lambda x: x.deselect())

        self.lo_newProject.addStretch()
        self.lo_newProject.addWidget(self.w_new)
        self.lo_newProject.addWidget(self.w_open)
        self.lo_newProject.addStretch()
        self.lo_newProjectV.addStretch()
        self.lo_newProjectV.addWidget(self.w_newProject)
        self.lo_newProjectV.addWidget(self.w_bottomWidgets)
        self.w_newProjectV.setParent(self)
        self.w_newProjectV.setGeometry(
            0, 0, self.l_header.width(), self.l_header.height()
        )

        ssu = self.core.getConfig("globals", "showonstartup")
        if ssu is None:
            ssu = True

        if self.core.appPlugin.pluginName == "Standalone":
            self.chb_startup.setVisible(False)

        self.chb_startup.setChecked(ssu)

    @err_catcher(name=__name__)
    def resizeEvent(self, event: QResizeEvent) -> None:
        """Reposition header widget on window resize.
        
        Args:
            event: Resize event.
        """
        self.w_newProjectV.setGeometry(
            0, 0, self.l_header.width(), self.l_header.height()
        )

    @err_catcher(name=__name__)
    def refreshUi(self) -> None:
        """Reload and display all available projects in the grid."""
        self._projects = None
        self.projectWidgets = []
        for idx in reversed(range(self.lo_projects.count())):
            item = self.lo_projects.takeAt(idx)
            w = item.widget()
            if w:
                w.setParent(None)
                w.deleteLater()

        projects = self.getProjects()
        for project in projects:
            w_prj = self.getProjectWidgetClass()(self, project.copy(), minHeight=1)
            w_prj.signalDoubleClicked.connect(self.openProject)
            w_prj.signalRemoved.connect(self.refreshUi)
            w_prj.signalSelect.connect(self.itemSelected)
            self.projectWidgets.append(w_prj)
            self.lo_projects.addWidget(
                w_prj,
                int(self.lo_projects.count() / 3),
                1 + (self.lo_projects.count() % 3) + (self.lo_projects.count() % 3),
            )

        sp_projectsR = QSpacerItem(0, 0, QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.lo_projects.setColumnStretch(0, 100)
        sp_projectsL = QSpacerItem(0, 0, QSizePolicy.Expanding, QSizePolicy.Fixed)
        sp_projectsR2 = QSpacerItem(0, 0, QSizePolicy.Expanding, QSizePolicy.Fixed)
        sp_projectsL2 = QSpacerItem(0, 0, QSizePolicy.Expanding, QSizePolicy.Fixed)
        sp_projectsB = QSpacerItem(0, 0, QSizePolicy.Fixed, QSizePolicy.Expanding)
        self.lo_projects.addItem(sp_projectsR, 0, 0)
        self.lo_projects.setColumnStretch(0, 100)
        self.lo_projects.addItem(sp_projectsL, 0, 2)
        self.lo_projects.setColumnStretch(2, 100)
        if len(projects) > 1:
            self.lo_projects.addItem(sp_projectsR2, 0, 4)
            self.lo_projects.setColumnStretch(4, 100)
            if len(projects) > 2:
                self.lo_projects.addItem(sp_projectsL2, 0, 6)
                self.lo_projects.setColumnStretch(6, 100)

        self.lo_projects.addItem(sp_projectsB, self.lo_projects.rowCount(), 0)
        self.w_scrollParent.setHidden(not bool(projects))
        for widget in self.projectWidgets:
            if widget.data.get("configPath", None) == self.core.prismIni:
                widget.select()

    @err_catcher(name=__name__)
    def itemSelected(self, item: Any, event: Optional[QMouseEvent] = None) -> None:
        """Handle project item selection with multi-select support.
        
        Args:
            item: Selected project widget.
            event: Optional mouse event. Defaults to None.
        """
        if not self.allowDeselect:
            return

        mods = QApplication.keyboardModifiers()
        if item.isSelected():
            if mods == Qt.ControlModifier and (not event or event.button() == Qt.LeftButton):
                item.deselect()
        else:
            if mods != Qt.ControlModifier:
                self.deselectItems(ignore=[item])

    @err_catcher(name=__name__)
    def deselectItems(self, ignore: Optional[List] = None) -> None:
        """Deselect all project widgets except those in ignore list.
        
        Args:
            ignore: Optional list of widgets to skip. Defaults to None.
        """
        for item in self.projectWidgets:
            if ignore and item in ignore:
                continue

            item.deselect()

    @err_catcher(name=__name__)
    def startupChanged(self, state: int) -> None:
        """Handle "open on startup" checkbox state change.
        
        Args:
            state: Checkbox state (0=unchecked, 2=checked).
        """
        if state == 0:
            self.core.setConfig("globals", "showonstartup", False)
        elif state == 2:
            self.core.setConfig("globals", "showonstartup", True)

    @err_catcher(name=__name__)
    def getProjects(self) -> List[Dict]:
        """Get list of available projects with caching.
        
        Returns:
            List of project dictionaries.
        """
        if not hasattr(self, "_projects") or self._projects is None:
            self._projects = self.core.projects.getAvailableProjects(includeCurrent=True)

        return self._projects

    @err_catcher(name=__name__)
    def getSelectedItems(self) -> List[Any]:
        """Get list of currently selected project widgets.
        
        Returns:
            List of selected project widgets.
        """
        items = []
        for item in self.projectWidgets:
            if item.isSelected():
                items.append(item)

        return items

    @err_catcher(name=__name__)
    def showEvent(self, event: QShowEvent) -> None:
        """Emit signal when dialog is shown.
        
        Args:
            event: Show event.
        """
        self.signalShowing.emit()


class DragWidget(QWidget):
    """Widget that allows parent window to be dragged by mouse.
    
    Used as draggable header for frameless dialogs.
    
    Attributes:
        startPos (QPoint): Starting position of drag operation
    """

    @err_catcher(name=__name__)
    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Record starting position when mouse is pressed.
        
        Args:
            event: Mouse press event.
        """
        self.startPos = event.pos()

    @err_catcher(name=__name__)
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """Move parent window as mouse is dragged.
        
        Args:
            event: Mouse move event.
        """
        if event.buttons() == Qt.LeftButton:
            diff = event.pos() - self.startPos
            newpos = self.parent().pos() + diff
            self.parent().move(newpos)


class CreateAssetDlg(PrismWidgets.CreateItem):
    """Dialog for creating new assets with optional thumbnail and metadata.
    
    Extends CreateItem to add thumbnail, description, and metadata fields
    for asset creation.
    
    Attributes:
        core: PrismCore instance
        parentDlg: Parent dialog
        thumbXres (int): Thumbnail width in pixels
        thumbYres (int): Thumbnail height in pixels
        imgPath (str): Path to thumbnail image
        pmap (QPixmap): Thumbnail pixmap
    """

    def __init__(self, core: Any, parent: Optional[QWidget] = None, startText: Optional[str] = None) -> None:
        """Initialize CreateAssetDlg.
        
        Args:
            core: PrismCore instance.
            parent: Parent widget. Defaults to None.
            startText: Initial text for asset name. Defaults to None.
        """
        startText = startText or ""
        super(CreateAssetDlg, self).__init__(startText=startText.lstrip("/"), core=core, mode="assetHierarchy", allowChars=["/"])
        self.parentDlg = parent
        self.core = core
        self.thumbXres = 250
        self.thumbYres = 141
        self.imgPath = ""
        self.pmap = None
        self.setupUi_()

    @err_catcher(name=__name__)
    def setupUi_(self) -> None:
        """Setup the dialog UI with thumbnail, description, and metadata fields."""
        self.setWindowTitle("Create Asset...")
        self.core.parentWindow(self, parent=self.parentDlg)

        iconPath = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "create.png"
        )
        icon = self.core.media.getColoredIcon(iconPath)
        self.buttonBox.buttons()[0].setIcon(icon)

        iconPath = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "delete.png"
        )
        icon = self.core.media.getColoredIcon(iconPath)
        self.buttonBox.buttons()[2].setIcon(icon)

        self.w_item.setContentsMargins(0, 0, 0, 0)
        self.e_item.setFocus()
        self.e_item.setToolTip("Asset name or comma separated list of asset names.\nParent nFolders can be included using slashes.")
        self.l_item.setText("Asset(s):")
        # self.l_assetIcon = QLabel()
        # self.w_item.layout().insertWidget(0, self.l_assetIcon)
        # iconPath = os.path.join(
        #     self.core.prismRoot, "Scripts", "UserInterfacesPrism", "asset.png"
        # )
        # icon = self.core.media.getColoredIcon(iconPath)
        # self.l_assetIcon.setPixmap(icon.pixmap(15, 15))

        self.layout().setContentsMargins(20, 20, 20, 20)

        self.w_thumbnail = QWidget()
        self.lo_thumbnail = QHBoxLayout(self.w_thumbnail)
        self.lo_thumbnail.setContentsMargins(0, 0, 0, 0)
        self.l_thumbnailStr = QLabel("Thumbnail:")
        self.l_thumbnail = QLabel()
        self.lo_thumbnail.addWidget(self.l_thumbnailStr)
        self.lo_thumbnail.addWidget(self.l_thumbnail)
        self.layout().insertWidget(self.layout().indexOf(self.buttonBox)-2, self.w_thumbnail)

        self.w_taskPreset = QWidget()
        self.lo_taskPreset = QHBoxLayout(self.w_taskPreset)
        self.lo_taskPreset.setContentsMargins(0, 0, 0, 0)
        self.l_taskPreset = QLabel("Task Preset:")
        self.chb_taskPreset = QCheckBox()
        self.cb_taskPreset = QComboBox()
        self.cb_taskPreset.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.lo_taskPreset.addWidget(self.l_taskPreset)
        self.lo_taskPreset.addStretch()
        self.lo_taskPreset.addWidget(self.chb_taskPreset)
        self.lo_taskPreset.addWidget(self.cb_taskPreset)
        self.cb_taskPreset.setEnabled(self.chb_taskPreset.isChecked())
        self.chb_taskPreset.toggled.connect(self.cb_taskPreset.setEnabled)
        presets = self.core.projects.getAssetTaskPresets()
        if presets:
            for preset in presets:
                self.cb_taskPreset.addItem(preset.get("name", ""), preset)

            self.layout().insertWidget(self.layout().indexOf(self.buttonBox)-2, self.w_taskPreset)

        self.l_info = QLabel("Description:")
        self.layout().insertWidget(self.layout().indexOf(self.buttonBox)-2, self.l_info)
        self.te_text = QTextEdit()
        self.layout().insertWidget(self.layout().indexOf(self.buttonBox)-2, self.te_text)

        import MetaDataWidget
        self.w_meta = MetaDataWidget.MetaDataWidget(self.core)
        self.layout().insertWidget(
            self.layout().indexOf(self.buttonBox)-2, self.w_meta
        )
        # self.spacer = QSpacerItem(0, 0, QSizePolicy.Expanding, QSizePolicy.Expanding)
        # self.layout().insertItem(
        #     self.layout().indexOf(self.buttonBox), self.spacer
        # )

        imgFile = os.path.join(
            self.core.projects.getFallbackFolder(), "noFileSmall.jpg"
        )
        pmap = self.core.media.getPixmapFromPath(imgFile)
        if pmap:
            self.l_thumbnail.setMinimumSize(pmap.width(), pmap.height())
            self.l_thumbnail.setPixmap(pmap)

        self.l_thumbnail.setContextMenuPolicy(Qt.CustomContextMenu)

        self.l_thumbnail.mouseReleaseEvent = self.previewMouseReleaseEvent
        self.l_thumbnail.customContextMenuRequested.connect(self.rclThumbnail)
        self.resize(450, 550)

    @err_catcher(name=__name__)
    def sizeHint(self) -> QSize:
        """Get preferred size for dialog.
        
        Returns:
            Preferred dialog size.
        """
        return QSize(450, 450)

    @err_catcher(name=__name__)
    def previewMouseReleaseEvent(self, event: QMouseEvent) -> None:
        """Handle mouse click on thumbnail to show context menu.
        
        Args:
            event: Mouse release event.
        """
        if event.type() == QEvent.MouseButtonRelease:
            if event.button() == Qt.LeftButton:
                self.rclThumbnail()

    @err_catcher(name=__name__)
    def rclThumbnail(self, pos: Optional[QPoint] = None) -> None:
        """Show context menu for thumbnail with capture/browse/paste options.
        
        Args:
            pos: Optional menu position. Defaults to None.
        """
        rcmenu = QMenu(self)

        copAct = QAction("Capture thumbnail", self)
        copAct.triggered.connect(self.capturePreview)
        rcmenu.addAction(copAct)

        copAct = QAction("Browse thumbnail...", self)
        copAct.triggered.connect(self.browsePreview)
        rcmenu.addAction(copAct)

        clipAct = QAction("Paste thumbnail from clipboard", self)
        clipAct.triggered.connect(self.pastePreviewFromClipboard)
        rcmenu.addAction(clipAct)

        rcmenu.exec_(QCursor.pos())

    @err_catcher(name=__name__)
    def capturePreview(self) -> None:
        """Capture screen area as thumbnail preview.
        
        Shows screen capture tool, scales to thumbnail size, and sets as pixmap.
        """
        from PrismUtils import ScreenShot

        previewImg = ScreenShot.grabScreenArea(self.core)

        if previewImg:
            previewImg = self.core.media.scalePixmap(
                previewImg,
                self.thumbXres,
                self.thumbYres,
            )
            self.setPixmap(previewImg)

    @err_catcher(name=__name__)
    def pastePreviewFromClipboard(self) -> None:
        """Paste image from clipboard as thumbnail."""
        pmap = self.core.media.getPixmapFromClipboard()
        if not pmap:
            self.core.popup("No image in clipboard.", parent=self)
            return

        pmap = self.core.media.scalePixmap(
            pmap,
            self.thumbXres,
            self.thumbYres,
        )
        self.setPixmap(pmap)

    @err_catcher(name=__name__)
    def browsePreview(self) -> None:
        """Browse for image file to use as thumbnail."""
        formats = "Image File (*.jpg *.png *.exr)"

        imgPath = QFileDialog.getOpenFileName(
            self, "Select thumbnail-image", self.imgPath, formats
        )[0]

        if not imgPath:
            return

        if os.path.splitext(imgPath)[1] == ".exr":
            pmsmall = self.core.media.getPixmapFromExrPath(
                imgPath,
                width=self.thumbXres,
                height=self.thumbYres,
            )
        else:
            pm = self.core.media.getPixmapFromPath(imgPath)
            if not pm or pm.width() == 0:
                warnStr = "Cannot read image: %s" % imgPath
                self.core.popup(warnStr, parent=self)
                return

            pmsmall = self.core.media.scalePixmap(
                pm,
                self.thumbXres,
                self.thumbYres,
            )

        self.setPixmap(pmsmall)

    @err_catcher(name=__name__)
    def setPixmap(self, pmsmall: QPixmap) -> None:
        """Set the thumbnail pixmap.
        
        Args:
            pmsmall: Pixmap to use as thumbnail.
        """
        self.pmap = pmsmall
        self.l_thumbnail.setMinimumSize(self.pmap.width(), self.pmap.height())
        self.l_thumbnail.setPixmap(self.pmap)

    @err_catcher(name=__name__)
    def getDescription(self) -> str:
        """Get the asset description text.
        
        Returns:
            Asset description.
        """
        return self.te_text.toPlainText()
    
    @err_catcher(name=__name__)
    def getThumbnail(self) -> Optional[QPixmap]:
        """Get the thumbnail pixmap.
        
        Returns:
            Thumbnail pixmap or None.
        """
        return self.pmap


class CreateFolderDlg(PrismWidgets.CreateItem):
    """Dialog for creating new asset folders.
    
    Allows creating folder hierarchy within assets using slash separators.
    
    Attributes:
        core: PrismCore instance
        parentDlg: Parent dialog
    """

    def __init__(self, core: Any, parent: Optional[QWidget] = None, startText: Optional[str] = None) -> None:
        """Initialize CreateFolderDlg.
        
        Args:
            core: PrismCore instance.
            parent: Parent widget. Defaults to None.
            startText: Initial text for folder name. Defaults to None.
        """
        startText = startText or ""
        super(CreateFolderDlg, self).__init__(startText=startText.lstrip("/"), core=core, mode="assetHierarchy", allowChars=["/"])
        self.parentDlg = parent
        self.core = core
        self.setupUi_()

    @err_catcher(name=__name__)
    def setupUi_(self) -> None:
        """Setup the dialog UI with folder name field."""
        iconPath = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "create.png"
        )
        icon = self.core.media.getColoredIcon(iconPath)
        self.buttonBox.buttons()[0].setIcon(icon)

        iconPath = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "delete.png"
        )
        icon = self.core.media.getColoredIcon(iconPath)
        self.buttonBox.buttons()[2].setIcon(icon)

        self.core.parentWindow(self, parent=self.parentDlg)
        self.e_item.setFocus()
        self.e_item.setToolTip("Folder name or comma separated list of folder names.\nParent folders can be included using slashes.")
        self.setWindowTitle("Create Folder...")
        self.l_item.setText("Folder(s):")


class CreateProductDlg(QDialog):
    """Dialog for creating new products for entities.
    
    Allows selecting department, task, product name, and location for
    new export products.
    
    Attributes:
        core: PrismCore instance
        parentDlg: Parent dialog
        entity (Dict): Entity to create product for
    """

    def __init__(self, origin: Any, entity: Optional[Dict] = None) -> None:
        """Initialize CreateProductDlg.
        
        Args:
            origin: Parent dialog or widget.
            entity: Entity dictionary. Defaults to None.
        """
        super(CreateProductDlg, self).__init__()
        self.parentDlg = origin
        self.core = self.parentDlg.core
        self.core.parentWindow(self, parent=self.parentDlg)
        self.entity = entity
        self.setupUi_()

    @err_catcher(name=__name__)
    def sizeHint(self) -> QSize:
        """Get preferred dialog size.
        
        Returns:
            Preferred dialog size.
        """
        return QSize(300, 150)

    @err_catcher(name=__name__)
    def setupUi_(self) -> None:
        """Setup the dialog UI with department, task, product, and location fields."""
        self.setWindowTitle("Create Product")
        self.lo_main = QVBoxLayout(self)

        self.w_settings = QWidget()
        self.lo_settings = QGridLayout(self.w_settings)
        self.lo_settings.setContentsMargins(0, 9, 0, 9)

        row = 0
        if self.core.mediaProducts.getLinkedToTasks():
            self.l_department = QLabel("Department:")
            self.e_department = QLineEdit()
            self.e_department.textEdited.connect(lambda x: self.enableOk())
            self.b_department = QPushButton("▼")
            self.b_department.setMaximumSize(QSize(25, 16777215))
            self.b_department.clicked.connect(self.onDepartmentClicked)
            self.lo_settings.addWidget(self.l_department, row, 0)
            self.lo_settings.addWidget(self.e_department, row, 1)
            self.lo_settings.addWidget(self.b_department, row, 2)
            row += 1

            self.l_task = QLabel("Task:")
            self.e_task = QLineEdit()
            self.e_task.textEdited.connect(lambda x: self.enableOk())
            self.b_task = QPushButton("▼")
            self.b_task.setMaximumSize(QSize(25, 16777215))
            self.b_task.clicked.connect(self.onTaskClicked)
            self.lo_settings.addWidget(self.l_task, row, 0)
            self.lo_settings.addWidget(self.e_task, row, 1)
            self.lo_settings.addWidget(self.b_task, row, 2)
            row += 1

            fileName = self.core.getCurrentFileName()
            context = self.core.getScenefileData(fileName)

            dep = context.get("department") or ""
            if self.entity.get("type") == "asset":
                departments = self.core.projects.getAssetDepartments()
            elif self.entity.get("type") == "shot":
                departments = self.core.projects.getShotDepartments()
            else:
                departments = []

            if not dep and departments:
                dep = departments[0]["abbreviation"]

            task = context.get("task") or ""
            if not task and dep:
                tasks = self.core.entities.getCategories(self.entity, dep)
                dftTasks = self.core.entities.getDefaultTasksForDepartment(self.entity.get("type"), dep)
                for dftTask in dftTasks:
                    if dftTask not in tasks:
                        tasks.append(dftTask)

                if tasks:
                    task = sorted(tasks, key=lambda x: x.lower())[0]

            self.e_department.setText(dep)
            self.e_task.setText(task)

        self.l_product = QLabel("Product:")
        self.e_product = QLineEdit()
        self.e_product.textEdited.connect(lambda x: self.enableOk())
        self.lo_settings.addWidget(self.l_product, row, 0)
        self.lo_settings.addWidget(self.e_product, row, 1)
        row += 1

        self.l_location = QLabel("Location:")
        self.cb_location = QComboBox()
        locs = self.core.paths.getExportProductBasePaths()
        for loc in list(locs.keys()):
            self.cb_location.addItem(loc)

        self.lo_settings.addWidget(self.l_location, row, 0)
        self.lo_settings.addWidget(self.cb_location, row, 1)
        if len(locs) < 2:
            self.l_location.setHidden(True)
            self.cb_location.setHidden(True)

        row += 1

        self.bb_main = QDialogButtonBox()
        self.b_create = self.bb_main.addButton("Create", QDialogButtonBox.AcceptRole)
        self.bb_main.addButton("Cancel", QDialogButtonBox.RejectRole)
        self.b_create.setEnabled(False)
        self.bb_main.accepted.connect(self.createClicked)
        self.bb_main.rejected.connect(self.reject)

        self.lo_main.addWidget(self.w_settings)
        self.lo_main.addStretch()
        self.lo_main.addWidget(self.bb_main)

    @err_catcher(name=__name__)
    def onDepartmentClicked(self) -> None:
        """Show department selection menu (CreateProductDlg).
        
        Creates context menu with available asset or shot departments.
        """
        tmenu = QMenu(self)

        if self.entity.get("type") == "asset":
            departments = self.core.projects.getAssetDepartments()
        elif self.entity.get("type") == "shot":
            departments = self.core.projects.getShotDepartments()
        else:
            departments = []

        for dep in departments:
            tAct = QAction(dep["abbreviation"], self)
            tAct.triggered.connect(lambda x=None, d=dep["abbreviation"]: self.e_department.setText(d))
            tmenu.addAction(tAct)

        if not tmenu.isEmpty():
            tmenu.exec_(QCursor.pos())

    @err_catcher(name=__name__)
    def onTaskClicked(self) -> None:
        """Show task menu for product version creation."""
        tmenu = QMenu(self)

        tasks = self.core.entities.getCategories(self.entity, self.e_department.text())
        dftTasks = self.core.entities.getDefaultTasksForDepartment(self.entity.get("type"), self.e_department.text())
        for dftTask in dftTasks:
            if dftTask not in tasks:
                tasks.append(dftTask)

        for task in sorted(tasks, key=lambda x: x.lower()):
            tAct = QAction(task, self)
            tAct.triggered.connect(lambda x=None, t=task: self.e_task.setText(t))
            tmenu.addAction(tAct)

        if not tmenu.isEmpty():
            tmenu.exec_(QCursor.pos())

    @err_catcher(name=__name__)
    def createClicked(self) -> None:
        """Validate all inputs and accept dialog to create product version."""
        if self.core.mediaProducts.getLinkedToTasks():
            depText = self.core.validateLineEdit(self.e_department)
            if not depText:
                self.core.popup("Invalid department.")
                return

            taskText = self.core.validateLineEdit(self.e_task)
            if not taskText:
                self.core.popup("Invalid task.")
                return

        prdText = self.core.validateLineEdit(self.e_product)
        if not prdText:
            self.core.popup("Invalid product.")
            return

        self.accept()

    @err_catcher(name=__name__)
    def enableOk(self) -> None:
        """Enable/disable OK button based on input validation."""
        prdText = self.core.validateLineEdit(self.e_product)
        if self.core.mediaProducts.getLinkedToTasks():
            depText = self.core.validateLineEdit(self.e_department)
            taskText = self.core.validateLineEdit(self.e_task)
            valid = bool(prdText and depText and taskText)
        else:
            valid = bool(prdText)

        self.b_create.setEnabled(valid)


class CreateProductVersionDlg(QDialog):
    """Dialog for creating new product versions with file/folder selection.
    
    Allows creating product versions with version number, location, and
    file/folder path selection via drag & drop or browse. Renaming follows the
    project naming convention and is limited to a single file or sequence.
    
    Attributes:
        core: PrismCore instance
        parentDlg: Parent dialog
        entity (Dict): Entity to create version for
    """

    def __init__(self, origin: Any, entity: Optional[Dict] = None) -> None:
        """Initialize CreateProductVersionDlg.
        
        Args:
            origin: Parent dialog or widget.
            entity: Entity dictionary. Defaults to None.
        """
        super(CreateProductVersionDlg, self).__init__()
        self.parentDlg = origin
        self.core = self.parentDlg.core
        self.core.parentWindow(self, parent=self.parentDlg)
        self.entity = entity
        self.setupUi_()

    @err_catcher(name=__name__)
    def sizeHint(self) -> QSize:
        """Return size hint for CreateProductVersionDlg.
        
        Returns:
            QSize(500, 150)
        """
        return QSize(500, 150)

    @err_catcher(name=__name__)
    def setupUi_(self) -> None:
        """Set up the create product version dialog UI."""
        self.setWindowTitle("Create Version")
        self.lo_main = QVBoxLayout(self)

        self.w_settings = QWidget()
        self.lo_settings = QGridLayout(self.w_settings)
        self.lo_settings.setContentsMargins(0, 9, 0, 9)

        row = 0
        self.l_version = QLabel("Version:")
        self.sp_version = VersionSpinBox()
        self.sp_version.core = self.core
        self.sp_version.setRange(self.core.lowestVersion, 99999)
        self.lo_settings.addWidget(self.l_version, row, 0)
        self.lo_settings.addWidget(self.sp_version, row, 1)
        row += 1

        self.l_location = QLabel("Location:")
        self.cb_location = QComboBox()
        locs = self.core.paths.getExportProductBasePaths()
        for loc in list(locs.keys()):
            self.cb_location.addItem(loc)

        self.lo_settings.addWidget(self.l_location, row, 0)
        self.lo_settings.addWidget(self.cb_location, row, 1)
        if len(locs) < 2:
            self.l_location.setHidden(True)
            self.cb_location.setHidden(True)

        row += 1

        self.w_filePath = QWidget()
        self.w_filePath.setObjectName("fileWidget")
        self.l_filePathLabel = QLabel("File Path:")
        self.l_filePath = QLabel("< Click or Drag & Drop files >")
        self.l_filePath.setAlignment(Qt.AlignCenter)
        self.l_filePath.setCursor(Qt.PointingHandCursor)
        self.l_filePath.mouseReleaseEvent = self.fileMouseClickEvent
        self.lo_filePath = QHBoxLayout(self.w_filePath)
        self.lo_filePath.setContentsMargins(0, 20, 0, 20)
        self.lo_filePath.addWidget(self.l_filePath)
        self.lo_settings.addWidget(self.l_filePathLabel, row, 0)
        self.lo_settings.addWidget(self.w_filePath, row, 1)
        sizePolicy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.w_filePath.setSizePolicy(sizePolicy)
        self.w_filePath.setAcceptDrops(True)
        self.w_filePath.dragEnterEvent = self.fileDragEnterEvent
        self.w_filePath.dragMoveEvent = self.fileDragMoveEvent
        self.w_filePath.dragLeaveEvent = self.fileDragLeaveEvent
        self.w_filePath.dropEvent = self.fileDropEvent

        row += 1

        self.l_rename = QLabel("Rename files:")
        self.chb_rename = QCheckBox()
        self.chb_rename.setChecked(True)
        self.chb_rename.setToolTip(
            "When enabled, ingested files are renamed to match the project naming convention.\n"
            "Uncheck to keep the original file names. Sequence frame numbers are preserved.\n"
            "Renaming is not available for unrelated files or folders to avoid breaking references."
        )
        self.lo_settings.addWidget(self.l_rename, row, 0)
        self.lo_settings.addWidget(self.chb_rename, row, 1)
        row += 1

        self.bb_main = QDialogButtonBox()
        self.b_create = self.bb_main.addButton("Create", QDialogButtonBox.AcceptRole)
        self.bb_main.addButton("Cancel", QDialogButtonBox.RejectRole)
        self.bb_main.accepted.connect(self.createClicked)
        self.bb_main.rejected.connect(self.reject)

        self.lo_main.addWidget(self.w_settings)
        self.lo_main.addStretch()
        self.lo_main.addWidget(self.bb_main)

    @err_catcher(name=__name__)
    def fileMouseClickEvent(self, event: QMouseEvent) -> None:
        """Show context menu with file/folder options on click.
        
        Args:
            event: Mouse event.
        """
        if event.type() == QEvent.MouseButtonRelease:
            tmenu = QMenu(self)

            tAct = QAction("Select File...", self)
            tAct.triggered.connect(self.browseFile)
            tmenu.addAction(tAct)

            tAct = QAction("Select Folder...", self)
            tAct.triggered.connect(self.browseFolder)
            tmenu.addAction(tAct)

            tAct = QAction("Copy", self)
            tAct.triggered.connect(lambda: self.core.copyToClipboard(self.l_filePath.text()))
            tmenu.addAction(tAct)

            tAct = QAction("Open in Explorer", self)
            tAct.triggered.connect(self.openFolder)
            tmenu.addAction(tAct)

            tAct = QAction("Clear", self)
            tAct.triggered.connect(self.clearFiles)
            tmenu.addAction(tAct)

            tmenu.exec_(QCursor.pos())

    @err_catcher(name=__name__)
    def fileDragEnterEvent(self, e: QDrag) -> None:
        """Accept drag events with URLs.
        
        Args:
            e: Drag enter event.
        """
        if e.mimeData().hasUrls():
            e.accept()
        else:
            e.ignore()

    @err_catcher(name=__name__)
    def fileDragMoveEvent(self, e: QDrag) -> None:
        """Update visual feedback during drag operation.
        
        Args:
            e: Drag move event.
        """
        if e.mimeData().hasUrls():
            e.accept()
            self.w_filePath.setStyleSheet(
                "QWidget#fileWidget { border-style: dashed; border-color: rgb(100, 200, 100);  border-width: 2px; }"
            )
        else:
            e.ignore()

    @err_catcher(name=__name__)
    def fileDragLeaveEvent(self, e: QDrag) -> None:
        """Reset visual feedback when drag leaves widget.
        
        Args:
            e: Drag leave event.
        """
        self.w_filePath.setStyleSheet("")

    @err_catcher(name=__name__)
    def fileDropEvent(self, e: QDrop) -> None:
        """Handle dropped files/folders.
        
        Args:
            e: Drop event.
        """
        if e.mimeData().hasUrls():
            self.w_filePath.setStyleSheet("")
            e.setDropAction(Qt.LinkAction)
            e.accept()

            fname = [
                os.path.normpath(str(url.toLocalFile())) for url in e.mimeData().urls()
            ]
            self.setFilePaths("\n".join(fname))
        else:
            e.ignore()

    @err_catcher(name=__name__)
    def setFilePaths(self, paths: str) -> None:
        """Set source paths and prevent renaming unrelated files or folders."""
        self.l_filePath.setText(paths or "< Click or Drag & Drop files >")
        files = [path for path in paths.split("\n") if path]
        enabled = not files or self.core.products.canRenameProductFiles(files)
        if not enabled:
            self.chb_rename.setChecked(False)
        elif not self.chb_rename.isEnabled():
            self.chb_rename.setChecked(True)

        self.chb_rename.setEnabled(enabled)
        if enabled:
            self.chb_rename.setText("")
        elif any(os.path.isdir(path) for path in files):
            self.chb_rename.setText("(not available when ingesting folders)")
        else:
            self.chb_rename.setText("(not available when ingesting multiple files)")

    @err_catcher(name=__name__)
    def browseFolder(self) -> None:
        """Browse for folder to use as product version source."""
        startpath = self.l_filePath.text() or self.core.projectPath
        selectedPath = QFileDialog.getExistingDirectory(
            self, "Select folder", startpath
        )

        if selectedPath:
            self.setFilePaths(selectedPath.replace("\\", "/"))

    @err_catcher(name=__name__)
    def browseFile(self) -> None:
        """Browse for file to use as product version source."""
        startpath = self.l_filePath.text() or self.core.projectPath
        selectedFile = QFileDialog.getOpenFileName(
            self, "Select file", startpath
        )[0]

        if selectedFile:
            self.setFilePaths(selectedFile.replace("\\", "/"))

    @err_catcher(name=__name__)
    def openFolder(self) -> None:
        """Open the selected path in file explorer."""
        path = self.l_filePath.text()
        self.core.openFolder(path)

    @err_catcher(name=__name__)
    def clearFiles(self) -> None:
        """Clear the file path selection."""
        self.setFilePaths("")

    @err_catcher(name=__name__)
    def createClicked(self) -> None:
        """Accept dialog to create product version."""
        self.accept()


class CreateIdentifierDlg(QDialog):
    """Dialog for creating new render product identifiers.
    
    Allows creating identifiers for render products with department, task,
    identifier name, media type, and location.
    
    Attributes:
        core: PrismCore instance
        parentDlg: Parent dialog
        entity (Dict): Entity to create identifier for
    """

    def __init__(self, origin: Any, entity: Optional[Dict] = None) -> None:
        """Initialize CreateIdentifierDlg.
        
        Args:
            origin: Parent dialog or widget.
            entity: Entity dictionary. Defaults to None.
        """
        super(CreateIdentifierDlg, self).__init__()
        self.parentDlg = origin
        self.core = self.parentDlg.core
        self.core.parentWindow(self, parent=self.parentDlg)
        self.entity = entity
        self.setupUi_()

    @err_catcher(name=__name__)
    def sizeHint(self) -> QSize:
        """Get preferred dialog size.
        
        Returns:
            QSize with width 300, height 150
        """
        return QSize(300, 150)

    @err_catcher(name=__name__)
    def setupUi_(self) -> None:
        """Set up CreateIdentifierDlg UI with department, task, identifier, type, and location fields."""
        self.setWindowTitle("Create Identifier")
        self.lo_main = QVBoxLayout(self)

        self.w_settings = QWidget()
        self.lo_settings = QGridLayout(self.w_settings)
        self.lo_settings.setContentsMargins(0, 9, 0, 9)

        row = 0
        if self.core.mediaProducts.getLinkedToTasks():
            self.l_department = QLabel("Department:")
            self.e_department = QLineEdit()
            self.e_department.textEdited.connect(lambda x: self.enableOk())
            self.b_department = QPushButton("▼")
            self.b_department.setMaximumSize(QSize(25, 16777215))
            self.b_department.clicked.connect(self.onDepartmentClicked)
            self.lo_settings.addWidget(self.l_department, row, 0)
            self.lo_settings.addWidget(self.e_department, row, 1)
            self.lo_settings.addWidget(self.b_department, row, 2)
            row += 1

            self.l_task = QLabel("Task:")
            self.e_task = QLineEdit()
            self.e_task.textEdited.connect(lambda x: self.enableOk())
            self.b_task = QPushButton("▼")
            self.b_task.setMaximumSize(QSize(25, 16777215))
            self.b_task.clicked.connect(self.onTaskClicked)
            self.lo_settings.addWidget(self.l_task, row, 0)
            self.lo_settings.addWidget(self.e_task, row, 1)
            self.lo_settings.addWidget(self.b_task, row, 2)
            row += 1

            fileName = self.core.getCurrentFileName()
            context = self.core.getScenefileData(fileName)

            dep = context.get("department") or ""
            if self.entity.get("type") == "asset":
                departments = self.core.projects.getAssetDepartments()
            elif self.entity.get("type") == "shot":
                departments = self.core.projects.getShotDepartments()
            else:
                departments = []

            if not dep and departments:
                dep = departments[0]["abbreviation"]

            task = context.get("task") or ""
            if not task and dep:
                tasks = self.core.entities.getCategories(self.entity, dep)
                dftTasks = self.core.entities.getDefaultTasksForDepartment(self.entity.get("type"), dep)
                for dftTask in dftTasks:
                    if dftTask not in tasks:
                        tasks.append(dftTask)

                if tasks:
                    task = sorted(tasks, key=lambda x: x.lower())[0]

            self.e_department.setText(dep)
            self.e_task.setText(task)

        self.l_identifier = QLabel("Identifier:")
        self.e_identifier = QLineEdit()
        self.e_identifier.textEdited.connect(lambda x: self.enableOk())
        self.lo_settings.addWidget(self.l_identifier, row, 0)
        self.lo_settings.addWidget(self.e_identifier, row, 1)
        row += 1

        self.l_mediaType = QLabel("Type:")
        self.cb_mediaType = QComboBox()
        self.cb_mediaType.addItems(["3D", "2D", "Playblast", "External"])
        self.lo_settings.addWidget(self.l_mediaType, row, 0)
        self.lo_settings.addWidget(self.cb_mediaType, row, 1)
        row += 1

        self.l_location = QLabel("Location:")
        self.cb_location = QComboBox()
        locs = self.core.paths.getRenderProductBasePaths()
        for loc in list(locs.keys()):
            self.cb_location.addItem(loc)

        self.lo_settings.addWidget(self.l_location, row, 0)
        self.lo_settings.addWidget(self.cb_location, row, 1)
        if len(locs) < 2:
            self.l_location.setHidden(True)
            self.cb_location.setHidden(True)

        row += 1

        self.bb_main = QDialogButtonBox()
        self.b_create = self.bb_main.addButton("Create", QDialogButtonBox.AcceptRole)
        self.bb_main.addButton("Cancel", QDialogButtonBox.RejectRole)
        self.b_create.setEnabled(False)
        self.bb_main.accepted.connect(self.createClicked)
        self.bb_main.rejected.connect(self.reject)

        self.lo_main.addWidget(self.w_settings)
        self.lo_main.addStretch()
        self.lo_main.addWidget(self.bb_main)

    @err_catcher(name=__name__)
    def onDepartmentClicked(self) -> None:
        """Show department menu for identifier creation (CreateIdentifierDlg)."""
        tmenu = QMenu(self)

        if self.entity.get("type") == "asset":
            departments = self.core.projects.getAssetDepartments()
        elif self.entity.get("type") == "shot":
            departments = self.core.projects.getShotDepartments()
        else:
            departments = []

        for dep in departments:
            tAct = QAction(dep["abbreviation"], self)
            tAct.triggered.connect(lambda x=None, d=dep["abbreviation"]: self.e_department.setText(d))
            tmenu.addAction(tAct)

        if not tmenu.isEmpty():
            tmenu.exec_(QCursor.pos())

    @err_catcher(name=__name__)
    def onTaskClicked(self) -> None:
        """Show task menu for identifier creation."""
        tmenu = QMenu(self)

        tasks = self.core.entities.getCategories(self.entity, self.e_department.text())
        dftTasks = self.core.entities.getDefaultTasksForDepartment(self.entity.get("type"), self.e_department.text()) or []
        for dftTask in dftTasks:
            if dftTask not in tasks:
                tasks.append(dftTask)

        for task in sorted(tasks, key=lambda x: x.lower()):
            tAct = QAction(task, self)
            tAct.triggered.connect(lambda x=None, t=task: self.e_task.setText(t))
            tmenu.addAction(tAct)

        if not tmenu.isEmpty():
            tmenu.exec_(QCursor.pos())

    @err_catcher(name=__name__)
    def createClicked(self) -> None:
        """Validate inputs and accept dialog to create identifier."""
        if self.core.mediaProducts.getLinkedToTasks():
            depText = self.core.validateLineEdit(self.e_department)
            if not depText:
                self.core.popup("Invalid department.")
                return

            taskText = self.core.validateLineEdit(self.e_task)
            if not taskText:
                self.core.popup("Invalid task.")
                return

        idfText = self.core.validateLineEdit(self.e_identifier)
        if not idfText:
            self.core.popup("Invalid identifier.")
            return

        self.accept()

    @err_catcher(name=__name__)
    def enableOk(self) -> None:
        """Enable/disable Create button based on input validation."""
        idfText = self.core.validateLineEdit(self.e_identifier)
        if self.core.mediaProducts.getLinkedToTasks():
            depText = self.core.validateLineEdit(self.e_department)
            taskText = self.core.validateLineEdit(self.e_task)
            valid = bool(idfText and depText and taskText)
        else:
            valid = bool(idfText)

        self.b_create.setEnabled(valid)


class CreateMediaVersionDlg(QDialog):
    """Dialog for creating new media product versions.
    
    Simplified version dialog for media products with version number
    and location selection.
    
    Attributes:
        core: PrismCore instance
        parentDlg: Parent dialog
        entity (Dict): Entity to create version for
    """

    def __init__(self, origin: Any, entity: Optional[Dict] = None) -> None:
        """Initialize CreateMediaVersionDlg.
        
        Args:
            origin: Parent dialog or widget.
            entity: Entity dictionary. Defaults to None.
        """
        super(CreateMediaVersionDlg, self).__init__()
        self.parentDlg = origin
        self.core = self.parentDlg.core
        self.core.parentWindow(self, parent=self.parentDlg)
        self.entity = entity
        self.setupUi_()

    @err_catcher(name=__name__)
    def sizeHint(self) -> QSize:
        """Get preferred dialog size.
        
        Returns:
            QSize with width 300, height 150
        """
        return QSize(300, 150)

    @err_catcher(name=__name__)
    def setupUi_(self) -> None:
        """Set up CreateMediaVersionDlg UI with version spinner and location selector."""
        self.setWindowTitle("Create Version")
        self.lo_main = QVBoxLayout(self)

        self.w_settings = QWidget()
        self.lo_settings = QGridLayout(self.w_settings)
        self.lo_settings.setContentsMargins(0, 9, 0, 9)

        row = 0
        self.l_version = QLabel("Version:")
        self.sp_version = VersionSpinBox()
        self.sp_version.core = self.core
        self.sp_version.setRange(self.core.lowestVersion, 99999)
        self.lo_settings.addWidget(self.l_version, row, 0)
        self.lo_settings.addWidget(self.sp_version, row, 1)
        row += 1

        self.l_location = QLabel("Location:")
        self.cb_location = QComboBox()
        locs = self.core.paths.getRenderProductBasePaths()
        for loc in list(locs.keys()):
            self.cb_location.addItem(loc)

        self.lo_settings.addWidget(self.l_location, row, 0)
        self.lo_settings.addWidget(self.cb_location, row, 1)
        if len(locs) < 2:
            self.l_location.setHidden(True)
            self.cb_location.setHidden(True)

        row += 1

        self.bb_main = QDialogButtonBox()
        self.b_create = self.bb_main.addButton("Create", QDialogButtonBox.AcceptRole)
        self.bb_main.addButton("Cancel", QDialogButtonBox.RejectRole)
        self.bb_main.accepted.connect(self.createClicked)
        self.bb_main.rejected.connect(self.reject)

        self.lo_main.addWidget(self.w_settings)
        self.lo_main.addStretch()
        self.lo_main.addWidget(self.bb_main)

    @err_catcher(name=__name__)
    def createClicked(self) -> None:
        """Accept dialog to create media version."""
        self.accept()


class IngestMediaDlg(QDialog):
    """Dialog for ingesting media files into the project.
    
    Comprehensive dialog for importing external media with entity selection,
    department/task assignment, version control, and metadata.
    
    Attributes:
        core: PrismCore instance
        entity (Dict): Target entity for media
        parentDlg: Parent dialog
    """

    def __init__(self, core: Any, startText: str = "", entity: Optional[Dict] = None, parent: Optional[QWidget] = None) -> None:
        """Initialize IngestMediaDlg.
        
        Args:
            core: PrismCore instance.
            startText: Initial media path(s). Defaults to "".
            entity: Target entity dictionary. Defaults to None.
            parent: Parent widget. Defaults to None.
        """
        QDialog.__init__(self)
        self.core = core
        self.entity = entity
        self.core.parentWindow(self, parent=parent)
        self.setupUi()
        self.onMediaTypeChanged()
        self.setEntity(entity)
        if startText:
            self.setMediaPaths(startText)
            if len(self.l_mediaPath.text().split("\n")) > 10:
                self.resize(800, 800)

        self.sp_version.setValue(1)
        self.b_create.setEnabled(False)
        self.connectEvents()

    @err_catcher(name=__name__)
    def sizeHint(self) -> QSize:
        """Get preferred dialog size.
        
        Returns:
            QSize with width 800, height 200
        """
        return QSize(800, 200)

    @err_catcher(name=__name__)
    def setupUi(self) -> None:
        """Setup the comprehensive dialog UI with all media ingest fields."""
        self.setWindowTitle("Ingest Media")

        self.lo_main = QVBoxLayout(self)
        self.w_settings = QWidget()
        self.lo_settings = QGridLayout(self.w_settings)

        row = 0

        self.l_entity = QLabel("Entity:")
        self.w_entity = QWidget()
        self.lo_entity = QHBoxLayout(self.w_entity)
        self.w_entity.setCursor(Qt.PointingHandCursor)
        self.w_entity.mouseReleaseEvent = self.entityMouseClickEvent
        self.l_entityPreview = QLabel()
        self.l_entityName = QLabel()
        self.lo_entity.addWidget(self.l_entityPreview)
        self.lo_entity.addWidget(self.l_entityName)
        self.lo_settings.addWidget(self.l_entity, row, 0)
        self.lo_settings.addWidget(self.w_entity, row, 1)
        row += 1

        self.l_location = QLabel("Location:")
        self.cb_location = QComboBox()
        locs = self.core.paths.getRenderProductBasePaths()
        for loc in list(locs.keys()):
            self.cb_location.addItem(loc)

        self.lo_settings.addWidget(self.l_location, row, 0)
        self.lo_settings.addWidget(self.cb_location, row, 1)
        if len(locs) < 2:
            self.l_location.setHidden(True)
            self.cb_location.setHidden(True)

        row += 1

        if self.core.mediaProducts.getLinkedToTasks():
            self.l_department = QLabel("Department:")
            self.e_department = QLineEdit()
            self.e_department.textEdited.connect(lambda x: self.enableOk())
            self.b_department = QToolButton()
            self.b_department.setArrowType(Qt.DownArrow)
            self.b_department.setMaximumSize(QSize(25, 16777215))
            self.b_department.clicked.connect(self.onDepartmentClicked)
            self.lo_settings.addWidget(self.l_department, row, 0)
            self.lo_settings.addWidget(self.e_department, row, 1)
            self.lo_settings.addWidget(self.b_department, row, 2)
            row += 1

            self.l_task = QLabel("Task:")
            self.e_task = QLineEdit()
            self.e_task.textEdited.connect(lambda x: self.enableOk())
            self.b_task = QToolButton()
            self.b_task.setArrowType(Qt.DownArrow)
            self.b_task.setMaximumSize(QSize(25, 16777215))
            self.b_task.clicked.connect(self.onTaskClicked)
            self.lo_settings.addWidget(self.l_task, row, 0)
            self.lo_settings.addWidget(self.e_task, row, 1)
            self.lo_settings.addWidget(self.b_task, row, 2)
            row += 1

            fileName = self.core.getCurrentFileName()
            context = self.core.getScenefileData(fileName)

            dep = context.get("department") or ""
            if self.entity.get("type") == "asset":
                departments = self.core.projects.getAssetDepartments()
            elif self.entity.get("type") == "shot":
                departments = self.core.projects.getShotDepartments()
            else:
                departments = []

            if not dep and departments:
                dep = departments[0]["abbreviation"]

            task = context.get("task") or ""
            if not task and dep:
                tasks = self.core.entities.getCategories(self.entity, dep)
                dftTasks = self.core.entities.getDefaultTasksForDepartment(self.entity.get("type"), dep)
                for dftTask in dftTasks:
                    if dftTask not in tasks:
                        tasks.append(dftTask)

                if tasks:
                    task = sorted(tasks, key=lambda x: x.lower())[0]

            self.e_department.setText(dep)
            self.e_task.setText(task)

        self.l_identifier = QLabel("Identifier:")
        self.e_identifier = QLineEdit()
        self.e_identifier.textEdited.connect(lambda x: self.enableOk())
        self.cb_identifierType = QComboBox()
        self.cb_identifierType.addItem("3D", "3drenders")
        self.cb_identifierType.addItem("2D", "2drenders")
        self.cb_identifierType.addItem("Playblast", "playblasts")
        self.cb_identifierType.addItem("External", "externalMedia")
        self.cb_identifierType.currentIndexChanged.connect(self.onMediaTypeChanged)
        self.w_identifier = QWidget()
        self.lo_identifier = QHBoxLayout(self.w_identifier)
        self.lo_identifier.setContentsMargins(0, 0, 0, 0)
        self.lo_identifier.addWidget(self.e_identifier)
        self.lo_identifier.addWidget(self.cb_identifierType)
        self.b_identifier = QToolButton()
        self.b_identifier.setArrowType(Qt.DownArrow)
        self.b_identifier.setMaximumSize(QSize(25, 16777215))
        self.b_identifier.clicked.connect(self.onIdentifierClicked)
        self.lo_settings.addWidget(self.l_identifier, row, 0)
        self.lo_settings.addWidget(self.w_identifier, row, 1)
        self.lo_settings.addWidget(self.b_identifier, row, 2)
        row += 1

        self.l_version = QLabel("Version:")
        self.sp_version = VersionSpinBox()
        self.sp_version.core = self.core
        self.sp_version.setRange(self.core.lowestVersion, 99999)
        self.b_version = QToolButton()
        self.b_version.setArrowType(Qt.DownArrow)
        self.b_version.setMaximumSize(QSize(25, 16777215))
        self.b_version.clicked.connect(self.onVersionClicked)
        self.lo_settings.addWidget(self.l_version, row, 0)
        self.lo_settings.addWidget(self.sp_version, row, 1)
        self.lo_settings.addWidget(self.b_version, row, 2)
        row += 1

        self.l_aov = QLabel("AOV:")
        self.e_aov = QLineEdit()
        self.e_aov.setText("rgb")
        self.e_aov.textEdited.connect(lambda x: self.enableOk())
        self.b_aov = QToolButton()
        self.b_aov.setArrowType(Qt.DownArrow)
        self.b_aov.setMaximumSize(QSize(25, 16777215))
        self.b_aov.clicked.connect(self.onAovClicked)
        self.lo_settings.addWidget(self.l_aov, row, 0)
        self.lo_settings.addWidget(self.e_aov, row, 1)
        self.lo_settings.addWidget(self.b_aov, row, 2)
        row += 1

        self.l_rename = QLabel("Rename files:")
        self.chb_rename = QCheckBox()
        self.chb_rename.setChecked(True)
        self.chb_rename.setToolTip(
            "When enabled, ingested files are renamed to match the project naming convention "
            "(e.g. frame-padded sequence names).\n"
            "Uncheck to keep the original file names."
        )
        self.lo_settings.addWidget(self.l_rename, row, 0)
        self.lo_settings.addWidget(self.chb_rename, row, 1)
        row += 1

        self.w_mediaPath = QWidget()
        self.w_mediaPath.setObjectName("mediaWidget")
        self.l_mediaPathLabel = QLabel("Media Path:")
        self.l_mediaPath = QLabel("< Click or Drag & Drop media >")
        self.l_mediaPath.setAlignment(Qt.AlignCenter)
        self.l_mediaPath.setCursor(Qt.PointingHandCursor)
        self.l_mediaPath.mouseReleaseEvent = self.mediaMouseClickEvent
        self.lo_mediaPath = QHBoxLayout(self.w_mediaPath)
        self.lo_mediaPath.setContentsMargins(0, 20, 0, 20)
        self.lo_mediaPath.addWidget(self.l_mediaPath)
        self.sa_mediaPath = QScrollArea()
        self.sa_mediaPath.setWidgetResizable(True)
        self.sa_mediaPath.setWidget(self.w_mediaPath)
        self.lo_settings.addWidget(self.l_mediaPathLabel, row, 0)
        self.lo_settings.addWidget(self.sa_mediaPath, row, 1, 1, 2)
        self.w_mediaPath.setAcceptDrops(True)
        self.w_mediaPath.dragEnterEvent = self.mediaDragEnterEvent
        self.w_mediaPath.dragMoveEvent = self.mediaDragMoveEvent
        self.w_mediaPath.dragLeaveEvent = self.mediaDragLeaveEvent
        self.w_mediaPath.dropEvent = self.mediaDropEvent

        row += 1

        self.w_action = QWidget()
        self.l_action = QLabel("Action:")
        self.rb_copy = QRadioButton("Copy")
        self.rb_move = QRadioButton("Move")
        self.rb_link = QRadioButton("Link")
        self.lo_action = QHBoxLayout(self.w_action)
        self.lo_action.setContentsMargins(0, 0, 0, 0)
        self.lo_action.addStretch()
        self.lo_action.addWidget(self.rb_copy)
        self.lo_action.addWidget(self.rb_move)
        self.lo_action.addWidget(self.rb_link)
        self.lo_settings.addWidget(self.l_action, row, 0)
        self.lo_settings.addWidget(self.w_action, row, 1, 1, 2)
        self.rb_copy.setChecked(True)
        row += 1

        self.bb_main = QDialogButtonBox()
        self.b_create = self.bb_main.addButton("Create", QDialogButtonBox.AcceptRole)
        self.bb_main.addButton("Cancel", QDialogButtonBox.RejectRole)
        self.b_create.setEnabled(False)
        self.bb_main.accepted.connect(self.createClicked)
        self.bb_main.rejected.connect(self.reject)

        self.lo_main.addWidget(self.w_settings)
        # self.lo_main.addStretch()
        self.lo_main.addWidget(self.bb_main)

    @err_catcher(name=__name__)
    def entityMouseClickEvent(self, event: QMouseEvent) -> None:
        """Show entity selection dialog when entity widget is clicked.
        
        Args:
            event: Mouse event.
        """
        if event.type() == QEvent.MouseButtonRelease:
            if event.button() == Qt.LeftButton:
                if getattr(self, "dlg_entity", None):
                    self.dlg_entity.close()

                self.dlg_entity = self.core.getStateManager().entityDlg(self)
                self.dlg_entity.w_entities.editEntitiesOnDclick = False
                self.dlg_entity.w_entities.navigate(self.entity)
                self.dlg_entity.entitySelected.connect(lambda x: self.setEntity(x))
                self.dlg_entity.show()

    @err_catcher(name=__name__)
    def setEntity(self, entity: Dict[str, Any]) -> None:
        """Set and display target entity.
        
        Updates entity reference and displays entity preview thumbnail
        and formatted name.
        
        Args:
            entity: Entity dictionary with type and identification info
        """
        self.entity = entity
        pmap = self.core.entities.getEntityPreview(self.entity)
        if not pmap:
            pmap = self.core.media.emptyPrvPixmap

        pmap = self.core.media.scalePixmap(pmap, 107, 60, fitIntoBounds=False, crop=True)
        self.l_entityPreview.setPixmap(pmap)
        entityName = "%s - %s" % (self.entity["type"].capitalize(), self.core.entities.getEntityName(self.entity))
        self.l_entityName.setText(entityName)

    @err_catcher(name=__name__)
    def setMediaPaths(self, paths: str) -> None:
        """Set media file path(s) to ingest.
        
        If given a directory path, automatically expands to all files in directory
        (unless Ctrl key is held). Supports multiple paths separated by newlines.
        
        Args:
            paths: File path or newline-separated list of paths
        """
        pathList = paths.split("\n")
        if len(pathList) == 1 and os.path.isdir(pathList[0]):
            mods = QApplication.keyboardModifiers()
            if mods != Qt.ControlModifier:
                pathList = [os.path.join(pathList[0], x) for x in os.listdir(pathList[0])]
                paths = "\n".join(sorted(pathList))

        self.l_mediaPath.setText(paths)
        self.enableOk()

    @err_catcher(name=__name__)
    def mediaMouseClickEvent(self, event: QMouseEvent) -> None:
        """Show context menu for media path selection.
        
        Args:
            event: Mouse event.
        """
        if event.type() == QEvent.MouseButtonRelease:
            tmenu = QMenu(self)

            tAct = QAction("Select File...", self)
            tAct.triggered.connect(self.browseFile)
            tmenu.addAction(tAct)

            tAct = QAction("Select Folder...", self)
            tAct.triggered.connect(self.browseFolder)
            tmenu.addAction(tAct)

            tAct = QAction("Copy", self)
            tAct.triggered.connect(lambda: self.core.copyToClipboard(self.l_mediaPath.text()))
            tmenu.addAction(tAct)

            tAct = QAction("Open in Explorer", self)
            tAct.triggered.connect(self.openFolder)
            tmenu.addAction(tAct)

            tAct = QAction("Clear", self)
            tAct.triggered.connect(self.clearMedia)
            tmenu.addAction(tAct)

            tmenu.exec_(QCursor.pos())

    @err_catcher(name=__name__)
    def mediaDragEnterEvent(self, e: QDrag) -> None:
        """Accept drag events with URLs to media widget.
        
        Args:
            e: Drag enter event.
        """
        if e.mimeData().hasUrls():
            e.accept()
        else:
            e.ignore()

    @err_catcher(name=__name__)
    def mediaDragMoveEvent(self, e: QDrag) -> None:
        """Accept drag move events and apply visual feedback.
        
        Args:
            e: Drag move event.
        """
        if e.mimeData().hasUrls():
            e.accept()
            self.w_mediaPath.setStyleSheet(
                "QWidget#mediaWidget { border-style: dashed; border-color: rgb(100, 200, 100);  border-width: 2px; }"
            )
        else:
            e.ignore()

    @err_catcher(name=__name__)
    def mediaDragLeaveEvent(self, e: QDrag) -> None:
        """Remove visual feedback when drag exits media widget.
        
        Args:
            e: Drag leave event.
        """
        self.w_mediaPath.setStyleSheet("")

    @err_catcher(name=__name__)
    def mediaDropEvent(self, e: QDrag) -> None:
        """Handle dropped media files and set media paths.
        
        Args:
            e: Drop event.
        """
        if e.mimeData().hasUrls():
            self.w_mediaPath.setStyleSheet("")
            e.setDropAction(Qt.LinkAction)
            e.accept()

            fname = [
                os.path.normpath(str(url.toLocalFile())) for url in e.mimeData().urls()
            ]
            self.setMediaPaths("\n".join(fname))
            self.enableOk()
        else:
            e.ignore()

    @err_catcher(name=__name__)
    def onMediaTypeChanged(self, idx: Optional[int] = None) -> None:
        """Handle media type change, show/hide relevant fields.
        
        Args:
            idx: Combobox index (optional).
        """
        curType = self.cb_identifierType.currentData()
        self.l_aov.setHidden(curType != "3drenders")
        self.e_aov.setHidden(curType != "3drenders")
        self.b_aov.setHidden(curType != "3drenders")
        self.l_action.setHidden(curType != "externalMedia")
        self.w_action.setHidden(curType != "externalMedia")
        self.enableOk()

    @err_catcher(name=__name__)
    def onDepartmentClicked(self) -> None:
        """Show department selection menu (IngestMediaDlg).
        
        Displays context menu with available departments for the entity type.
        """
        tmenu = QMenu(self)

        if self.entity.get("type") == "asset":
            departments = self.core.projects.getAssetDepartments()
        elif self.entity.get("type") == "shot":
            departments = self.core.projects.getShotDepartments()
        else:
            departments = []

        for dep in departments:
            tAct = QAction(dep["abbreviation"], self)
            tAct.triggered.connect(lambda x=None, d=dep["abbreviation"]: self.e_department.setText(d))
            tmenu.addAction(tAct)

        if not tmenu.isEmpty():
            tmenu.exec_(QCursor.pos())

    @err_catcher(name=__name__)
    def onTaskClicked(self) -> None:
        """Show task selection menu.
        
        Displays context menu with available tasks/categories for the
        current entity and department.
        """
        tmenu = QMenu(self)

        tasks = self.core.entities.getCategories(self.entity, self.e_department.text())
        dftTasks = self.core.entities.getDefaultTasksForDepartment(self.entity.get("type"), self.e_department.text())
        for dftTask in dftTasks:
            if dftTask not in tasks:
                tasks.append(dftTask)

        if not tasks:
            return

        for task in sorted(tasks, key=lambda x: x.lower()):
            tAct = QAction(task, self)
            tAct.triggered.connect(lambda x=None, t=task: self.e_task.setText(t))
            tmenu.addAction(tAct)

        if not tmenu.isEmpty():
            tmenu.exec_(QCursor.pos())

    @err_catcher(name=__name__)
    def onIdentifierClicked(self) -> None:
        """Show identifier selection menu.
        
        Displays context menu with existing identifiers/products that match
        the current entity, department, and task selection.
        """
        tmenu = QMenu(self)

        entity = self.entity.copy()
        if self.core.mediaProducts.getLinkedToTasks():
            entity["department"] = self.e_department.text()
            entity["task"] = self.e_task.text()

        idfs = self.core.mediaProducts.getIdentifiersByType(entity)
        idfNames = []
        for mtype in idfs:
            for idf in idfs[mtype]:
                name = idf["identifier"]
                idfNames.append(name)

        for idfName in sorted(set(idfNames)):
            tAct = QAction(idfName, self)
            tAct.triggered.connect(lambda x=None, t=idfName: self.e_identifier.setText(t))
            tmenu.addAction(tAct)

        if not tmenu.isEmpty():
            tmenu.exec_(QCursor.pos())

    @err_catcher(name=__name__)
    def onVersionClicked(self) -> None:
        """Show version selection menu.
        
        Displays context menu with existing versions for the selected
        identifier/product, sorted by version number (newest first).
        """
        tmenu = QMenu(self)

        entity = self.entity.copy()
        if self.core.mediaProducts.getLinkedToTasks():
            entity["department"] = self.e_department.text()
            entity["task"] = self.e_task.text()

        entity["identifier"] = self.e_identifier.text()
        entity["mediaType"] = self.cb_identifierType.currentData()
        versions = self.core.mediaProducts.getVersionsFromIdentifier(entity)
        for version in sorted(versions, key=lambda x: x["version"], reverse=True):
            name = version["version"]
            tAct = QAction(name, self)
            intVersion = self.core.products.getIntVersionFromVersionName(name)
            if intVersion is None:
                continue

            tAct.triggered.connect(lambda x=None, t=intVersion: self.sp_version.setValue(t))
            tmenu.addAction(tAct)

        if not tmenu.isEmpty():
            tmenu.exec_(QCursor.pos())

    @err_catcher(name=__name__)
    def onAovClicked(self) -> None:
        """Show AOV selection menu for 3D renders.
        
        Displays context menu with available AOV passes from the selected
        version of a 3D render identifier.
        """
        tmenu = QMenu(self)

        entity = self.entity.copy()
        if self.core.mediaProducts.getLinkedToTasks():
            entity["department"] = self.e_department.text()
            entity["task"] = self.e_task.text()

        entity["identifier"] = self.e_identifier.text()
        entity["mediaType"] = self.cb_identifierType.currentData()
        entity["version"] = self.core.versionFormat % self.sp_version.value()
        aovs = self.core.mediaProducts.getAOVsFromVersion(entity)
        for aov in sorted(aovs, key=lambda x: x["aov"]):
            name = aov["aov"]
            tAct = QAction(name, self)
            tAct.triggered.connect(lambda x=None, t=name: self.e_aov.setText(t))
            tmenu.addAction(tAct)

        if not tmenu.isEmpty():
            tmenu.exec_(QCursor.pos())

    @err_catcher(name=__name__)
    def connectEvents(self) -> None:
        """Connect UI signals to their handlers."""
        self.e_identifier.textChanged.connect(lambda x: self.enableOk())

    @err_catcher(name=__name__)
    def browseFolder(self) -> None:
        """Open folder browser dialog for media selection.
        
        Launches file dialog to select a folder. Selected folder path
        is set as the media path.
        """
        curText = self.l_mediaPath.text()
        startpath = curText if curText and not curText.startswith("<") else self.core.projectPath
        selectedPath = QFileDialog.getExistingDirectory(
            self, "Select media folder", startpath
        )

        if selectedPath:
            self.setMediaPaths(selectedPath.replace("\\", "/"))

    @err_catcher(name=__name__)
    def browseFile(self) -> None:
        """Open file browser dialog for media selection.
        
        Launches file dialog to select a single file. Selected file path
        is set as the media path.
        """
        curText = self.l_mediaPath.text()
        startpath = curText if curText and not curText.startswith("<") else self.core.projectPath
        selectedFile = QFileDialog.getOpenFileName(
            self, "Select media file", startpath
        )[0]

        if selectedFile:
            self.setMediaPaths(selectedFile.replace("\\", "/"))

    @err_catcher(name=__name__)
    def openFolder(self) -> None:
        """Open current media path in system file explorer."""
        path = self.l_mediaPath.text()
        self.core.openFolder(path)

    @err_catcher(name=__name__)
    def clearMedia(self) -> None:
        """Clear media path, resetting to placeholder text."""
        self.setMediaPaths("< Click or Drag & Drop media >")

    @err_catcher(name=__name__)
    def enableOk(self) -> None:
        """Enable or disable Create button based on field validation.
        
        Checks that required fields (identifier, media path, and optionally
        department/task and AOV) are filled before enabling the Create button.
        """
        idfText = self.e_identifier.text()
        mediaText = self.l_mediaPath.text()
        mediaTextValid = bool(mediaText) and mediaText != "< Click or Drag & Drop media >"
        if self.core.mediaProducts.getLinkedToTasks():
            depText = self.e_department.text()
            taskText = self.e_task.text()
            valid = bool(idfText and mediaTextValid and depText and taskText)
        else:
            valid = bool(idfText and mediaTextValid)

        if self.cb_identifierType.currentData() == "3drenders":
            valid = valid and bool(self.e_aov.text())

        self.b_create.setEnabled(valid)

    @err_catcher(name=__name__)
    def createClicked(self) -> None:
        """Handle Create button click to validate and accept dialog.
        
        Validates required fields (department, task, identifier) and checks
        for invalid characters or existing versions before accepting the dialog.
        """
        if self.core.mediaProducts.getLinkedToTasks():
            depText = self.core.validateLineEdit(self.e_department)
            if not depText:
                self.core.popup("Invalid department.")
                return

            taskText = self.core.validateLineEdit(self.e_task)
            if not taskText:
                self.core.popup("Invalid task.")
                return

        idfText = self.core.validateLineEdit(self.e_identifier)
        if not idfText:
            self.core.popup("Invalid identifier.")
            return

        if self.cb_identifierType.currentData() == "3drenders":
            aovText = self.core.validateLineEdit(self.e_aov)
            if not aovText:
                self.core.popup("Invalid aov.")
                return

        mediaText = self.l_mediaPath.text()
        if not mediaText or mediaText == "< Click or Drag & Drop media >":
            self.core.popup("Invalid media path.")
            return

        self.accept()


class VersionSpinBox(QSpinBox):
    """Spin box that displays version numbers with leading zeros.
    
    Formats version numbers as v0001, v0002, etc.
    
    Attributes:
        core: PrismCore instance
    """

    def textFromValue(self, value: int) -> str:
        """Convert numeric value to version string with padding.
        
        Args:
            value: Version number.
        
        Returns:
            Formatted version string (e.g., "v0001").
        """
        return self.core.versionFormat % value

    def valueFromText(self, text: str) -> int:
        """Convert version string back to numeric value.
        
        Args:
            text: Version string (e.g., "v0001" or "V0001").
        
        Returns:
            Numeric version value (e.g., 1).
        """
        try:
            # Remove 'v' or 'V' prefix (case-insensitive) and convert to int
            cleaned = text.replace("v", "").replace("V", "")
            return int(cleaned)
        except ValueError:
            return self.minimum()

    def validate(self, text: str, pos: int) -> Tuple[Any, str, int]:
        """Validate input text to allow version format (v####).
        
        Args:
            text: Current input text.
            pos: Cursor position.
        
        Returns:
            Tuple of (QValidator.State, text, pos).
        """
        from qtpy.QtGui import QValidator
        
        if not text:
            return (QValidator.Intermediate, text, pos)
        
        # Allow partial input like "v", "v0", "v00", etc.
        if text.startswith("v") or text.startswith("V"):
            numPart = text[1:]
            if not numPart:
                return (QValidator.Intermediate, text, pos)
            
            if numPart.isdigit():
                value = int(numPart)
                if self.minimum() <= value <= self.maximum():
                    return (QValidator.Acceptable, text, pos)
                else:
                    return (QValidator.Intermediate, text, pos)
            else:
                return (QValidator.Invalid, text, pos)
        
        # Allow typing just digits (without "v")
        if text.isdigit():
            value = int(text)
            if self.minimum() <= value <= self.maximum():
                return (QValidator.Acceptable, text, pos)
            else:
                return (QValidator.Intermediate, text, pos)
        
        return (QValidator.Invalid, text, pos)


class StateDefaults(QGroupBox):
    """Group box for managing default state manager state configurations.
    
    Allows creating default state configurations for different entity/department/task
    combinations to automatically set up state manager when creating new scenefiles.
    
    Attributes:
        origin: Parent widget
        core: PrismCore instance
        items (List): List of StateDefaultItem widgets
    """

    def __init__(self, origin: Any, data: Optional[List] = None) -> None:
        """Initialize StateDefaults group box.
        
        Args:
            origin: Parent widget.
            data: Optional list of default state configurations. Defaults to None.
        """
        super(StateDefaults, self).__init__()
        self.origin = origin
        self.core = self.origin.core
        self.core.parentWindow(self)
        self.items = []

        self.loadLayout()
        self.connectEvents()
        if data:
            self.loadStateData(data)

    @err_catcher(name=__name__)
    def loadLayout(self) -> None:
        """Set up the layout with add button and items container."""
        self.w_add = QWidget()
        self.b_add = QToolButton()
        self.lo_add = QHBoxLayout()
        self.w_add.setLayout(self.lo_add)
        self.lo_add.addStretch()
        self.lo_add.addWidget(self.b_add)

        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "add.png"
        )
        icon = self.core.media.getColoredIcon(path)
        self.b_add.setIcon(icon)
        self.b_add.setIconSize(QSize(20, 20))
        self.b_add.setToolTip("Add State Type")
        if self.core.appPlugin.pluginName != "Standalone":
            self.b_add.setStyleSheet(
                "QWidget{padding: 0; border-width: 0px;background-color: transparent} QWidget:hover{border-width: 1px; }"
            )

        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "reset.png"
        )
        icon = self.core.media.getColoredIcon(path)

        self.lo_items = QVBoxLayout()
        self.lo_main = QVBoxLayout()
        self.setLayout(self.lo_main)
        self.lo_main.addLayout(self.lo_items)
        self.lo_main.addWidget(self.w_add)
        self.setTitle("State Defaults")

    @err_catcher(name=__name__)
    def connectEvents(self) -> None:
        """Connect add button signal."""
        self.b_add.clicked.connect(self.onAddClicked)

    @err_catcher(name=__name__)
    def onAddClicked(self) -> None:
        """Handle add button click - show state type menu.
        
        Displays menu with available state types that can be added as defaults.
        """
        pos = QCursor.pos()
        sm = self.core.getStateManager()
        if not sm:
            return

        menu = QMenu(self)
        typeNames = sm.getStateTypes()

        for typeName in typeNames:
            act = menu.addAction(typeName)
            act.triggered.connect(
                lambda x=None, typeName=typeName: self.addItem(
                    typeName
                )
            )

        if not menu.isEmpty():
            menu.exec_(pos)

    @err_catcher(name=__name__)
    def loadStateData(self, data: List[Dict[str, Any]]) -> None:
        """Load state default items from data list.
        
        Args:
            data: List of state default dictionaries with name, dftTasks, stateData keys
        """
        self.clearItems()
        for data in data:
            self.addItem(
                name=data["name"],
                dftTasks=data["dftTasks"],
                stateData=data["stateData"],
            )

    @err_catcher(name=__name__)
    def addItem(self, name: Optional[str] = None, dftTasks: Optional[Dict] = None, stateData: Optional[Dict] = None) -> "StateDefaultItem":
        """Add a new state default item.
        
        Args:
            name: State name. Defaults to None.
            dftTasks: Default tasks configuration. Defaults to None.
            stateData: State configuration data. Defaults to None.
        
        Returns:
            Created StateDefaultItem widget.
        """
        item = StateDefaultItem(self.origin, name)
        self.items.append(item)
        item.removed.connect(self.removeItem)
        item.signalItemDropped.connect(self.itemDropped)

        if name:
            item.setName(name)

        if dftTasks:
            item.setDftTasks(dftTasks)

        if stateData:
            item.setStateData(stateData)

        self.lo_items.addWidget(item)
        return item

    @err_catcher(name=__name__)
    def itemDropped(self, item: Any) -> None:
        """Handle item drop event for reordering.
        
        Args:
            item: StateDefaultItem being dropped
        """
        pos = QCursor.pos()
        targetItem = None
        for sitem in self.items:
            if sitem == item:
                continue

            rect = sitem.geometry()
            rpos = sitem.parent().mapFromGlobal(pos)
            if rect.contains(rpos):
                targetItem = sitem

        if targetItem:
            idx = self.lo_items.indexOf(item)
            targetIdx = self.lo_items.indexOf(targetItem)
            data = self.getItemData()
            itemData = data.pop(idx)
            data.insert(targetIdx, itemData)
            self.loadStateData(data)
        else:
            lo = self.lo_items
            widgets = [lo.itemAt(idx).widget() for idx in range(lo.count()) if lo.itemAt(idx).widget()]
            order = sorted(widgets, key=lambda i: i.pos().y())
            for idx, widget in enumerate(order):
                lo.takeAt(idx)
                lo.insertWidget(idx, widget)

    @err_catcher(name=__name__)
    def removeItem(self, item: Any) -> None:
        """Remove item from list and layout.
        
        Args:
            item: StateDefaultItem to remove
        """
        self.items.remove(item)
        idx = self.lo_items.indexOf(item)
        if idx != -1:
            w = self.lo_items.takeAt(idx)
            if w.widget():
                w.widget().deleteLater()

    @err_catcher(name=__name__)
    def clearItems(self) -> None:
        """Clear all items from the layout."""
        for idx in reversed(range(self.lo_items.count())):
            item = self.lo_items.takeAt(idx)
            w = item.widget()
            if w:
                w.setVisible(False)
                w.deleteLater()

        self.items = []

    @err_catcher(name=__name__)
    def getItemData(self) -> List[Dict[str, Any]]:
        """Get data from all state default items.
        
        Returns:
            List of dictionaries with name, dftTasks, stateData keys
        """
        itemData = []
        for idx in range(self.lo_items.count()):
            w = self.lo_items.itemAt(idx)
            widget = w.widget()
            if widget:
                if isinstance(widget, StateDefaultItem):
                    sdata = {
                        "name": widget.name(),
                        "dftTasks": widget.dftTasks(),
                        "stateData": widget.stateData(),
                    }
                    itemData.append(sdata)

        return itemData


class StateDefaultItem(QWidget):

    removed = Signal(object)
    signalItemDropped = Signal(object)

    def __init__(self, origin: Any, typename: str) -> None:
        """Initialize StateDefaultItem.
        
        Args:
            origin: Parent widget
            typename: State type name (e.g., "ImportFile", "Playblast")
        """
        super(StateDefaultItem, self).__init__()
        self.origin = origin
        self.core = self.origin.core
        self.typename = typename
        self.drag_start_pos = None
        self.loadLayout()
        self.setDftTasks({
            "entities": ["*"],
            "departments": ["*"],
            "tasks": ["*"],
            "useExpression": False,
            "expression": "# set the variable \"result\" to True or False to decide when the state settings should get applied.\n# Example:\n#\n# context = core.getScenefileData(core.getCurrentFileName())\n# if context.get(\"department\") == \"rig\":\n#     result = True\n# else:\n#     result = False",
        })

    @err_catcher(name=__name__)
    def loadLayout(self) -> None:
        """Set up the item layout with reorder handle, type label, edit buttons."""
        self.l_reorder = QLabel()
        self.l_reorder.setToolTip("Reorder")
        self.l_typeName = QLabel(self.typename)
        self.l_typeName.setToolTip("State Type")
        self.l_default = QLabel("Default for:")
        self.l_defaultEntity = QLabel()
        self.l_defaultEntity.setWordWrap(True)
        self.b_editDft = QToolButton()
        self.b_editDft.clicked.connect(self.editDefaultsClicked)
        self.b_editDft.setToolTip("Select for which tasks this state settings will be used as a default...")
        iconPath = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "edit.png"
        )
        icon = self.core.media.getColoredIcon(iconPath)
        self.b_editDft.setIcon(icon)
        self.b_states = QToolButton()
        self.b_states.setToolTip("Configure state settings...")
        self.b_states.clicked.connect(self.configureStates)

        iconPath = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "reorder.png"
        )
        icon = self.core.media.getColoredIcon(iconPath)
        self.l_reorder.setPixmap(icon.pixmap(20, 20))

        iconPath = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "configure.png"
        )
        icon = self.core.media.getColoredIcon(iconPath)
        self.b_states.setIcon(icon)

        self.b_remove = QToolButton()
        self.b_remove.clicked.connect(lambda: self.removed.emit(self))

        self.lo_dft = QHBoxLayout()
        self.lo_dft.addWidget(self.l_default)
        self.lo_dft.addWidget(self.l_defaultEntity)
        self.lo_dft.addWidget(self.b_editDft)
        self.lo_dft.addStretch()
        self.lo_dft.setContentsMargins(0, 0, 0, 0)

        self.lo_main = QHBoxLayout()
        self.lo_main.setContentsMargins(0, 0, 0, 0)
        self.setLayout(self.lo_main)
        self.lo_main.addWidget(self.l_reorder)

        self.lo_main.addWidget(self.l_typeName, 10)
        self.lo_main.addWidget(self.b_states)
        self.lo_main.addLayout(self.lo_dft, 20)
        
        self.lo_main.addWidget(self.b_remove)

        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "delete.png"
        )
        icon = self.core.media.getColoredIcon(path)
        self.b_remove.setIcon(icon)
        self.b_remove.setIconSize(QSize(20, 20))
        self.b_remove.setToolTip("Delete")
        if self.core.appPlugin.pluginName != "Standalone":
            self.b_remove.setStyleSheet(
                "QWidget{padding: 0; border-width: 0px;background-color: transparent} QWidget:hover{border-width: 1px; }"
            )

    @err_catcher(name=__name__)
    def editDefaultsClicked(self) -> None:
        """Open dialog to edit default task settings.
        
        Creates and displays DefaultTasksWindow dialog allowing users to configure
        which entities, departments, and tasks this preset applies to by default.
        """
        self.dlg_defaults = DefaultTasksWindow(self)
        self.dlg_defaults.signalSaved.connect(self.setDftTasks)
        self.dlg_defaults.show()

    @err_catcher(name=__name__)
    def configureStates(self) -> None:
        """Open the selective default-state settings dialog."""
        if self.core.appPlugin.pluginName == "Standalone":
            showPopup = self.core.getConfig("globals", "showStandaloneStateDefaultsPopup", config="user")
            if showPopup is not False:
                msg = "DCC specific state settings are not visible in Prism Standalone.\n\nTo configure the defaults for all state settings, please open this window inside of your DCC."
                result = self.core.popup(msg, severity="info", notShowAgain=True)
                if result and result.get("notShowAgain"):
                    self.core.setConfig("globals", "showStandaloneStateDefaultsPopup", val=False, config="user")

        self.dlg_stateDefaults = DefaultStateSettingsWindow(self)
        self.dlg_stateDefaults.signalSaved.connect(self.setStateData)
        self.dlg_stateDefaults.show()

    @err_catcher(name=__name__)
    def name(self) -> str:
        """Get the state type name.
        
        Returns:
            State type name
        """
        return self.l_typeName.text()

    @err_catcher(name=__name__)
    def setName(self, name: str) -> None:
        """Set the state type name.
        
        Args:
            name: State type name
        """
        return self.l_typeName.setText(name)

    @err_catcher(name=__name__)
    def dftTasks(self) -> Dict[str, Any]:
        """Get default task configuration.
        
        Returns:
            Dictionary with entities, departments, tasks, useExpression, expression keys
        """
        return self._dftTasks

    @err_catcher(name=__name__)
    def setDftTasks(self, tasks: Dict[str, Any]) -> None:
        """Set default task configuration and update display label.
        
        Args:
            tasks: Dictionary with entities, departments, tasks, useExpression, expression keys
        """
        self._dftTasks = tasks
        display_data = self.core.projects._get_default_task_scope_display(self._dftTasks)
        self.l_defaultEntity.setText(display_data["label"])
        self.l_defaultEntity.setToolTip(display_data["tooltip"])

    @err_catcher(name=__name__)
    def stateData(self) -> Optional[Dict[str, Any]]:
        """Get the stored state configuration data.
        
        Returns:
            State configuration dictionary or None
        """
        return getattr(self, "_stateData", None)

    @err_catcher(name=__name__)
    def setStateData(self, stateData: Dict[str, Any]) -> None:
        """Set the state configuration data.
        
        Args:
            stateData: State configuration dictionary
        """
        self._stateData = stateData

    def mouseMoveEvent(self, event: Any) -> None:
        """Handle mouse move for drag operation.
        
        Args:
            event: Mouse event
        """
        if self.drag_start_pos is not None:
            # While left button is clicked the widget will move along with the mouse
            self.move(self.pos() + event.pos() - self.drag_start_pos)
        super(StateDefaultItem, self).mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: Any) -> None:
        """Handle mouse release - complete drag operation.
        
        Args:
            event: Mouse event
        """
        if self.drag_start_pos is None:
            return

        self.setCursor(Qt.ArrowCursor)
        super(StateDefaultItem, self).mouseReleaseEvent(event)
        if (self.pos() + self.drag_start_pos) != QCursor.pos():
            self.signalItemDropped.emit(self)
        self.drag_start_pos = None

    @err_catcher(name=__name__)
    def mousePressEvent(self, event: Any) -> None:
        """Handle mouse press - start drag operation.
        
        Args:
            event: Mouse event
        """
        if event.button() == Qt.LeftButton:
            self.setCursor(Qt.ClosedHandCursor)
            self.drag_start_pos = event.pos()
            self.raise_()

        super(StateDefaultItem, self).mousePressEvent(event)


class DefaultStateSettingsWindow(QDialog):
    """Dialog for selecting the individual settings saved as state defaults."""

    signalSaved = Signal(object)

    def __init__(self, origin: StateDefaultItem) -> None:
        super(DefaultStateSettingsWindow, self).__init__()
        self.origin = origin
        self.core = origin.core
        self.stateType = origin.name()
        self.settingWidgets = {}
        self.factorySettings = self.getStateProperties({})
        self.setupUi()
        self.updateSettings(origin.stateData() or {})

    @err_catcher(name=__name__)
    def getStateProperties(self, settings: Dict[str, Any]) -> Dict[str, Any]:
        """Return settings exposed by a temporary state UI."""
        import StateManager

        dlg = StateManager.getStateWindow(
            self.core,
            self.stateType,
            settings=settings,
            connectBBox=False,
            parent=self,
        )
        if not dlg:
            return {}

        properties = dlg.stateItem.ui.getStateProps()
        dlg.close()
        dlg.deleteLater()
        return properties

    @err_catcher(name=__name__)
    def setupUi(self) -> None:
        """Build one selectable value row for every factory state setting."""
        self.setWindowTitle("Default State Settings - %s" % self.stateType)
        self.core.parentWindow(self, parent=self.origin)
        self.resize(560, 520)
        self.lo_main = QVBoxLayout(self)
        self.sa_settings = QScrollArea()
        self.sa_settings.setWidgetResizable(True)
        self.w_settings = QWidget()
        self.lo_settings = QVBoxLayout(self.w_settings)
        self.lo_settings.setContentsMargins(0, 0, 0, 0)
        self.lo_settings.setSpacing(4)
        self.w_settings.setContextMenuPolicy(Qt.CustomContextMenu)
        self.w_settings.customContextMenuRequested.connect(self.showSettingsMenu)
        self.sa_settings.setWidget(self.w_settings)
        self.lo_main.addWidget(self.sa_settings)

        for name in sorted(self.factorySettings):
            self.addSetting(name, self.factorySettings[name])

        self.b_getSettings = QPushButton("Get Settings from State UI")
        self.b_getSettings.clicked.connect(self.openStateUi)
        self.lo_main.addWidget(self.b_getSettings)

        self.bb_main = QDialogButtonBox()
        self.bb_main.addButton("Save", QDialogButtonBox.AcceptRole)
        self.bb_main.addButton("Cancel", QDialogButtonBox.RejectRole)
        self.bb_main.accepted.connect(self.saveSettings)
        self.bb_main.rejected.connect(self.reject)
        self.lo_main.addWidget(self.bb_main)

    @err_catcher(name=__name__)
    def addSetting(self, name: str, value: Any) -> None:
        """Add a selectable state setting row."""
        if name in self.settingWidgets:
            return

        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        checkbox = QCheckBox(name)
        valueField = QLineEdit(self.formatValue(value))
        valueField.setEnabled(False)
        checkbox.toggled.connect(valueField.setEnabled)
        layout.addWidget(checkbox)
        layout.addWidget(valueField, 1)
        self.lo_settings.addWidget(row)
        self.settingWidgets[name] = (checkbox, valueField)

    @err_catcher(name=__name__)
    def showSettingsMenu(self, pos: QPoint) -> None:
        """Show actions for selecting or clearing all setting overrides."""
        menu = QMenu(self)
        checkAll = menu.addAction("Check All")
        checkAll.triggered.connect(lambda: self.setAllSettingsChecked(True))
        uncheckAll = menu.addAction("Uncheck All")
        uncheckAll.triggered.connect(lambda: self.setAllSettingsChecked(False))
        menu.exec_(self.w_settings.mapToGlobal(pos))

    @err_catcher(name=__name__)
    def setAllSettingsChecked(self, checked: bool) -> None:
        """Set the checked state for every setting override row."""
        for checkbox, valueField in self.settingWidgets.values():
            checkbox.setChecked(checked)

    @err_catcher(name=__name__)
    def formatValue(self, value: Any) -> str:
        """Format values so typed non-string settings can be edited safely."""
        return value if isinstance(value, str) else repr(value)

    @err_catcher(name=__name__)
    def updateSettings(self, settings: Dict[str, Any], selectSettings: bool = True) -> None:
        """Populate rows and optionally select settings from saved overrides."""
        for name, value in settings.items():
            if name not in self.settingWidgets:
                self.addSetting(name, value)
            checkbox, valueField = self.settingWidgets[name]
            if selectSettings:
                checkbox.setChecked(True)
            valueField.setText(self.formatValue(value))

    @err_catcher(name=__name__)
    def openStateUi(self) -> None:
        """Open the full state UI and capture all of its resulting settings."""
        import StateManager

        self.dlg_state = StateManager.getStateWindow(
            self.core,
            self.stateType,
            settings=self.origin.stateData(),
            connectBBox=False,
            parent=self,
        )
        if not self.dlg_state:
            self.core.popup("Failed to create state. Check logs for details.")
            return

        self.dlg_state.setWindowTitle("Default State Settings - %s" % self.stateType)
        self.dlg_state.bb_settings.buttons()[0].setText("Apply")
        self.dlg_state.bb_settings.accepted.connect(self.captureStateUiSettings)
        self.dlg_state.bb_settings.rejected.connect(self.dlg_state.reject)
        self.dlg_state.show()

    @err_catcher(name=__name__)
    def captureStateUiSettings(self) -> None:
        """Copy state UI values while preserving selected setting overrides."""
        self.updateSettings(
            self.dlg_state.stateItem.ui.getStateProps(), selectSettings=False
        )
        self.dlg_state.close()

    def castValue(self, name: str, value: str) -> Any:
        """Cast edited text to the type used by the factory state setting."""
        factoryValue = self.factorySettings.get(name)
        if isinstance(factoryValue, str):
            return value
        if isinstance(factoryValue, bool):
            if value.strip().lower() in ("true", "1", "yes", "on"):
                return True
            if value.strip().lower() in ("false", "0", "no", "off"):
                return False
            raise ValueError("Expected True or False")
        if factoryValue is None:
            return None if value.strip() == "None" else value
        if isinstance(factoryValue, int):
            return int(value)
        if isinstance(factoryValue, float):
            return float(value)
        if isinstance(factoryValue, (list, tuple, dict, set)):
            parsed = ast.literal_eval(value)
            if not isinstance(parsed, type(factoryValue)):
                raise ValueError("Expected %s" % type(factoryValue).__name__)
            return parsed
        return value

    @err_catcher(name=__name__)
    def saveSettings(self) -> None:
        """Save only settings whose checkboxes are selected."""
        settings = {}
        try:
            for name, (checkbox, valueField) in self.settingWidgets.items():
                if checkbox.isChecked():
                    settings[name] = self.castValue(name, valueField.text())
        except (ValueError, SyntaxError) as error:
            self.core.popup('Invalid value for "%s": %s' % (name, error), parent=self)
            return

        self.signalSaved.emit(settings)
        self.accept()


class StatePresets(QGroupBox):
    """Group box for managing state manager presets.
    
    Allows creating and managing reusable state presets that can be
    automatically applied to state managers based on entity/department/task criteria.
    
    Attributes:
        origin: Parent widget
        core: PrismCore instance
        items (List): List of PresetItem widgets
    """

    def __init__(self, origin: Any, data: Optional[List] = None) -> None:
        """Initialize StatePresets group box.
        
        Args:
            origin: Parent widget.
            data: Optional list of preset configurations. Defaults to None.
        """
        super(StatePresets, self).__init__()
        self.origin = origin
        self.core = self.origin.core
        self.core.parentWindow(self)
        self.items = []

        self.loadLayout()
        self.connectEvents()
        if data:
            self.loadPresetData(data)

    @err_catcher(name=__name__)
    def loadLayout(self) -> None:
        """Setup the UI layout with add button and preset items container."""
        self.w_add = QWidget()
        self.b_add = QToolButton()
        self.lo_add = QHBoxLayout()
        self.w_add.setLayout(self.lo_add)
        self.lo_add.addStretch()
        self.lo_add.addWidget(self.b_add)

        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "add.png"
        )
        icon = self.core.media.getColoredIcon(path)
        self.b_add.setIcon(icon)
        self.b_add.setIconSize(QSize(20, 20))
        self.b_add.setToolTip("Add Preset")
        if self.core.appPlugin.pluginName != "Standalone":
            self.b_add.setStyleSheet(
                "QWidget{padding: 0; border-width: 0px;background-color: transparent} QWidget:hover{border-width: 1px; }"
            )

        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "reset.png"
        )
        icon = self.core.media.getColoredIcon(path)

        self.lo_items = QVBoxLayout()
        self.lo_main = QVBoxLayout()
        self.setLayout(self.lo_main)
        self.lo_main.addLayout(self.lo_items)
        self.lo_main.addWidget(self.w_add)
        self.setTitle("State Presets")

    @err_catcher(name=__name__)
    def connectEvents(self) -> None:
        """Connect UI signals to handlers."""
        self.b_add.clicked.connect(self.addItem)

    @err_catcher(name=__name__)
    def loadPresetData(self, data: List[Dict]) -> None:
        """Load preset data and create preset items.

        Presets without default-task scopes retain the item's unassigned scope.
        
        Args:
            data: List of preset configuration dictionaries.
        """
        self.clearItems()
        for data in data:
            self.addItem(
                name=data["name"],
                dftTasks=data.get("dftTasks"),
                states=data["states"],
            )

    @err_catcher(name=__name__)
    def addItem(self, name: Optional[str] = None, dftTasks: Optional[Dict] = None, states: Optional[Dict] = None) -> "PresetItem":
        """Add a new preset item to the list.
        
        Args:
            name: Preset name. Defaults to None.
            dftTasks: Default task configuration. Defaults to None.
            states: State manager configuration. Defaults to None.
        
        Returns:
            The created PresetItem widget.
        """
        item = PresetItem(self.origin)
        self.items.append(item)
        item.removed.connect(self.removeItem)
        item.signalItemDropped.connect(self.itemDropped)

        if name:
            item.setName(name)

        if dftTasks:
            item.setDftTasks(dftTasks)

        if states:
            item.setStates(states)

        self.lo_items.addWidget(item)
        return item

    @err_catcher(name=__name__)
    def itemDropped(self, item: "PresetItem") -> None:
        """Handle preset item drag and drop reordering.
        
        Args:
            item: The preset item that was dropped.
        """
        pos = QCursor.pos()
        targetItem = None
        for sitem in self.items:
            if sitem == item:
                continue

            rect = sitem.geometry()
            rpos = sitem.parent().mapFromGlobal(pos)
            if rect.contains(rpos):
                targetItem = sitem

        if targetItem:
            idx = self.lo_items.indexOf(item)
            targetIdx = self.lo_items.indexOf(targetItem)
            data = self.getItemData()
            itemData = data.pop(idx)
            data.insert(targetIdx, itemData)
            self.loadPresetData(data)
        else:
            lo = self.lo_items
            widgets = [lo.itemAt(idx).widget() for idx in range(lo.count()) if lo.itemAt(idx).widget()]
            order = sorted(widgets, key=lambda i: i.pos().y())
            for idx, widget in enumerate(order):
                lo.takeAt(idx)
                lo.insertWidget(idx, widget)

    @err_catcher(name=__name__)
    def removeItem(self, item: "PresetItem") -> None:
        """Remove a preset item from the list.
        
        Args:
            item: The preset item to remove.
        """
        self.items.remove(item)
        idx = self.lo_items.indexOf(item)
        if idx != -1:
            w = self.lo_items.takeAt(idx)
            if w.widget():
                w.widget().deleteLater()

    @err_catcher(name=__name__)
    def clearItems(self) -> None:
        """Remove all preset items from the list."""
        for idx in reversed(range(self.lo_items.count())):
            item = self.lo_items.takeAt(idx)
            w = item.widget()
            if w:
                w.setVisible(False)
                w.deleteLater()

        self.items = []

    @err_catcher(name=__name__)
    def getItemData(self) -> List[Dict]:
        """Get data from all preset items.
        
        Returns:
            List of preset configuration dictionaries.
        """
        itemData = []
        for idx in range(self.lo_items.count()):
            w = self.lo_items.itemAt(idx)
            widget = w.widget()
            if widget:
                if isinstance(widget, PresetItem):
                    sdata = {
                        "name": widget.name(),
                        "dftTasks": widget.dftTasks(),
                        "states": widget.states(),
                    }
                    itemData.append(sdata)

        return itemData


class PresetItem(QWidget):
    """Widget representing a single state manager preset.
    
    Allows configuring preset name, default tasks, and state manager states
    that can be automatically applied when creating new scenefiles.
    
    Attributes:
        origin: Parent widget
        core: PrismCore instance
        drag_start_pos: Starting position for drag operations
        removed (Signal): Emitted when item is removed
        signalItemDropped (Signal): Emitted when item is dropped for reordering
    """

    removed = Signal(object)
    signalItemDropped = Signal(object)

    def __init__(self, origin: Any) -> None:
        """Initialize PresetItem widget.
        
        Args:
            origin: Parent widget.
        """
        super(PresetItem, self).__init__()
        self.origin = origin
        self.core = self.origin.core
        self.drag_start_pos = None
        self.loadLayout()
        self.setDftTasks({
            "entities": [],
            "departments": [],
            "tasks": [],
            "useExpression": False,
            "expression": "# set the variable \"result\" to True or False to decide when the preset should get applied.\n# Example:\n#\n# context = core.getScenefileData(core.getCurrentFileName())\n# if context.get(\"department\") == \"rig\":\n#     result = True\n# else:\n#     result = False",
        })

    @err_catcher(name=__name__)
    def loadLayout(self) -> None:
        """Create and arrange UI layout for preset item.
        
        Initializes all widgets including name input, state configuration button,
        default task selector, and removal button. Sets up icons and tooltips.
        """
        self.l_reorder = QLabel()
        self.l_reorder.setToolTip("Reorder")
        self.l_name = QLabel("    Name:")
        self.e_name = QLineEdit()
        self.e_name.setPlaceholderText("Name")
        self.e_name.setToolTip("Name")
        self.l_default = QLabel("Default for:")
        self.l_defaultEntity = QLabel()
        self.l_defaultEntity.setWordWrap(True)
        self.b_editDft = QToolButton()
        self.b_editDft.clicked.connect(self.editDefaultsClicked)
        self.b_editDft.setToolTip("Select for which tasks this preset will be used as a default...")
        iconPath = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "edit.png"
        )
        icon = self.core.media.getColoredIcon(iconPath)
        self.b_editDft.setIcon(icon)
        self.l_states = QLabel("    States:")
        self.b_states = QToolButton()
        self.b_states.setToolTip("Configure states...")
        self.b_states.clicked.connect(self.configureStates)

        iconPath = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "reorder.png"
        )
        icon = self.core.media.getColoredIcon(iconPath)
        self.l_reorder.setPixmap(icon.pixmap(20, 20))

        iconPath = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "configure.png"
        )
        icon = self.core.media.getColoredIcon(iconPath)
        self.b_states.setIcon(icon)

        self.b_remove = QToolButton()
        self.b_remove.clicked.connect(lambda: self.removed.emit(self))

        self.lo_dft = QHBoxLayout()
        self.lo_dft.addWidget(self.l_default)
        self.lo_dft.addWidget(self.l_defaultEntity)
        self.lo_dft.addWidget(self.b_editDft)
        self.lo_dft.addStretch()
        self.lo_dft.setContentsMargins(0, 0, 0, 0)

        self.lo_main = QHBoxLayout()
        self.lo_main.setContentsMargins(0, 0, 0, 0)
        self.setLayout(self.lo_main)
        self.lo_main.addWidget(self.l_reorder)

        # self.lo_main.addWidget(self.l_name)
        self.lo_main.addWidget(self.e_name, 10)
        # self.lo_main.addWidget(self.l_states)
        self.lo_main.addWidget(self.b_states)
        self.lo_main.addLayout(self.lo_dft, 20)
        
        self.lo_main.addWidget(self.b_remove)

        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "delete.png"
        )
        icon = self.core.media.getColoredIcon(path)
        self.b_remove.setIcon(icon)
        self.b_remove.setIconSize(QSize(20, 20))
        self.b_remove.setToolTip("Delete")
        if self.core.appPlugin.pluginName != "Standalone":
            self.b_remove.setStyleSheet(
                "QWidget{padding: 0; border-width: 0px;background-color: transparent} QWidget:hover{border-width: 1px; }"
            )

    @err_catcher(name=__name__)
    def editDefaultsClicked(self) -> None:
        """Open dialog to edit default task settings.
        
        Creates and displays DefaultTasksWindow dialog allowing users to configure
        which entities, departments, and tasks this preset applies to by default.
        """
        self.dlg_defaults = DefaultTasksWindow(self)
        self.dlg_defaults.signalSaved.connect(self.setDftTasks)
        self.dlg_defaults.show()

    @err_catcher(name=__name__)
    def configureStates(self) -> None:
        """Open state manager to configure preset states.
        
        Launches a standalone state manager instance allowing users to configure
        which states should be included in this preset. Any existing state manager
        window for this preset is closed first. Loads existing states if available.
        """
        if hasattr(self, "smPreset") and self.smPreset.isVisible():
            self.smPreset.close()

        windowTitle = "State Preset - %s" % self.name()
        self.smPreset = self.core.stateManager(openUi=False, new_instance=True, standalone=True)
        if not self.smPreset:
            self.core.popup("Unable to open State Manager. Check logs for details.")
            return

        self.smPreset.setWindowTitle(windowTitle)
        self.smPreset.gb_publish.setHidden(True)
        self.smPreset.bb_main = QDialogButtonBox()
        self.smPreset.bb_main.addButton("Save", QDialogButtonBox.AcceptRole)
        self.smPreset.bb_main.addButton("Cancel", QDialogButtonBox.RejectRole)
        self.smPreset.bb_main.accepted.connect(lambda: self.onStateManagerSaveClicked(self.smPreset))
        self.smPreset.bb_main.rejected.connect(self.smPreset.close)
        self.smPreset.centralwidget.layout().addWidget(self.smPreset.bb_main)
        self.smPreset.centralwidget.layout().setContentsMargins(0, 9, 9, 9)
        if self.states():
            self.smPreset.loadStates(self.states())

        self.smPreset.show()

    @err_catcher(name=__name__)
    def onStateManagerSaveClicked(self, sm: Any) -> None:
        """Save state manager configuration and close dialog.
        
        Args:
            sm: State manager instance to save from.
        """
        self.setStates(sm.getStateSettings())
        sm.close()

    @err_catcher(name=__name__)
    def name(self) -> str:
        """Get the preset name.
        
        Returns:
            Preset name.
        """
        return self.e_name.text()

    @err_catcher(name=__name__)
    def setName(self, name: str) -> None:
        """Set the preset name.
        
        Args:
            name: Name to set for the preset.
        """
        return self.e_name.setText(name)

    @err_catcher(name=__name__)
    def dftTasks(self) -> Dict[str, Any]:
        """Get default task configuration.
        
        Returns:
            Dictionary containing entities, departments, tasks lists,
            and optional expression settings.
        """
        return self._dftTasks

    @err_catcher(name=__name__)
    def setDftTasks(self, tasks: Dict[str, Any]) -> None:
        """Set default task configuration and update display.
        
        Updates the internal task configuration and refreshes the display label
        to show which entities, departments, and tasks this preset applies to.
        
        Args:
            tasks: Dictionary containing 'entities', 'departments', 'tasks' lists,
                and optional 'useExpression' and 'expression' fields.
        """
        self._dftTasks = tasks
        display_data = self.core.projects._get_default_task_scope_display(self._dftTasks)
        self.l_defaultEntity.setText(display_data["label"])
        self.l_defaultEntity.setToolTip(display_data["tooltip"])

    @err_catcher(name=__name__)
    def states(self) -> Optional[Dict]:
        """Get the state manager configuration.
        
        Returns:
            State manager settings dictionary or None.
        """
        return getattr(self, "_states", None)

    @err_catcher(name=__name__)
    def setStates(self, states: Dict) -> None:
        """Set the state manager configuration.
        
        Args:
            states: State manager settings dictionary.
        """
        self._states = states

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """Handle mouse move for drag operation.
        
        Args:
            event: Mouse move event.
        """
        if self.drag_start_pos is not None:
            # While left button is clicked the widget will move along with the mouse
            self.move(self.pos() + event.pos() - self.drag_start_pos)
        super(PresetItem, self).mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """Handle mouse release to complete drag operation.
        
        Args:
            event: Mouse release event.
        """
        if self.drag_start_pos is None:
            return

        self.setCursor(Qt.ArrowCursor)
        super(PresetItem, self).mouseReleaseEvent(event)
        if (self.pos() + self.drag_start_pos) != QCursor.pos():
            self.signalItemDropped.emit(self)
        self.drag_start_pos = None

    @err_catcher(name=__name__)
    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Handle mouse press to initiate drag operation.
        
        When left button is pressed, changes cursor to closed hand and records
        starting position for drag-and-drop reordering of preset items.
        
        Args:
            event: Mouse press event.
        """
        if event.button() == Qt.LeftButton:
            self.setCursor(Qt.ClosedHandCursor)
            self.drag_start_pos = event.pos()
            self.raise_()

        super(PresetItem, self).mousePressEvent(event)


class DefaultPresetScenes(QGroupBox):
    """Widget for managing default preset scenefiles.
    
    Provides interface for adding, removing, and configuring default preset
    scenefiles that can be applied based on entity/department/task rules.
    
    Attributes:
        origin: Parent widget
        core: PrismCore instance
        items (List): List of DefaultPresetScenesItem widgets
    """

    def __init__(self, origin: Any, data: Optional[List[Dict]] = None) -> None:
        """Initialize DefaultPresetScenes widget.
        
        Args:
            origin: Parent widget.
            data: Optional initial preset data to load. Defaults to None.
        """
        super(DefaultPresetScenes, self).__init__()
        self.origin = origin
        self.core = self.origin.core
        self.core.parentWindow(self)
        self.items = []

        self.loadLayout()
        self.connectEvents()
        if data:
            self.loadPresetData(data)

    @err_catcher(name=__name__)
    def loadLayout(self) -> None:
        """Create and arrange UI layout.
        
        Initializes all widgets including the add button, items layout,
        and main group box structure.
        """
        self.w_add = QWidget()
        self.b_add = QToolButton()
        self.lo_add = QHBoxLayout()
        self.w_add.setLayout(self.lo_add)
        self.lo_add.addStretch()
        self.lo_add.addWidget(self.b_add)

        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "add.png"
        )
        icon = self.core.media.getColoredIcon(path)
        self.b_add.setIcon(icon)
        self.b_add.setIconSize(QSize(20, 20))
        self.b_add.setToolTip("Add Preset")
        if self.core.appPlugin.pluginName != "Standalone":
            self.b_add.setStyleSheet(
                "QWidget{padding: 0; border-width: 0px;background-color: transparent} QWidget:hover{border-width: 1px; }"
            )

        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "reset.png"
        )
        icon = self.core.media.getColoredIcon(path)

        self.lo_items = QVBoxLayout()
        self.lo_main = QVBoxLayout()
        self.setLayout(self.lo_main)
        self.lo_main.addLayout(self.lo_items)
        self.lo_main.addWidget(self.w_add)
        self.setTitle("Default Preset Scenefiles")

    @err_catcher(name=__name__)
    def connectEvents(self) -> None:
        """Connect UI event handlers.
        
        Sets up signal connections for add button and other UI interactions.
        """
        self.b_add.clicked.connect(self.addItem)

    @err_catcher(name=__name__)
    def loadPresetData(self, data: List[Dict]) -> None:
        """Load preset data and populate items.
        
        Clears existing items and creates new items from the provided data.
        
        Args:
            data: List of dictionaries containing preset scenefile configurations,
                each with 'name' and 'dftTasks' keys.
        """
        self.clearItems()
        for data in data:
            self.addItem(
                name=data["name"],
                dftTasks=data["dftTasks"],
            )

    @err_catcher(name=__name__)
    def addItem(self, name: Optional[str] = None, dftTasks: Optional[Dict] = None) -> Any:
        """Add new preset scenefile item.
        
        Creates a new DefaultPresetScenesItem widget and adds it to the layout.
        
        Args:
            name: Optional preset scenefile name. Defaults to None.
            dftTasks: Optional default task configuration. Defaults to None.
            
        Returns:
            The created DefaultPresetScenesItem widget.
        """
        item = DefaultPresetScenesItem(self.origin)
        self.items.append(item)
        item.removed.connect(self.removeItem)
        item.signalItemDropped.connect(self.itemDropped)

        if name:
            item.setName(name)

        if dftTasks:
            item.setDftTasks(dftTasks)

        self.lo_items.addWidget(item)
        return item

    @err_catcher(name=__name__)
    def itemDropped(self, item: Any) -> None:
        """Handle preset item drop for reordering.
        
        Args:
            item: PresetItem being dropped
        """
        pos = QCursor.pos()
        targetItem = None
        for sitem in self.items:
            if sitem == item:
                continue

            rect = sitem.geometry()
            rpos = sitem.parent().mapFromGlobal(pos)
            if rect.contains(rpos):
                targetItem = sitem

        if targetItem:
            idx = self.lo_items.indexOf(item)
            targetIdx = self.lo_items.indexOf(targetItem)
            data = self.getItemData()
            itemData = data.pop(idx)
            data.insert(targetIdx, itemData)
            self.loadPresetData(data)
        else:
            lo = self.lo_items
            widgets = [lo.itemAt(idx).widget() for idx in range(lo.count()) if lo.itemAt(idx).widget()]
            order = sorted(widgets, key=lambda i: i.pos().y())
            for idx, widget in enumerate(order):
                lo.takeAt(idx)
                lo.insertWidget(idx, widget)

    @err_catcher(name=__name__)
    def removeItem(self, item: Any) -> None:
        """Remove preset scenefile item.
        
        Removes the specified item from the items list and UI layout.
        
        Args:
            item: DefaultPresetScenesItem to remove.
        """
        self.items.remove(item)
        idx = self.lo_items.indexOf(item)
        if idx != -1:
            w = self.lo_items.takeAt(idx)
            if w.widget():
                w.widget().deleteLater()

    @err_catcher(name=__name__)
    def clearItems(self) -> None:
        """Clear all preset scenefile items.
        
        Removes and deletes all DefaultPresetScenesItem widgets from the layout
        and clears the items list.
        """
        for idx in reversed(range(self.lo_items.count())):
            item = self.lo_items.takeAt(idx)
            w = item.widget()
            if w:
                w.setVisible(False)
                w.deleteLater()

        self.items = []

    @err_catcher(name=__name__)
    def getItemData(self) -> List[Dict]:
        """Get data from all preset scenefile items.
        
        Collects name and default task configuration from all items.
        
        Returns:
            List of dictionaries containing 'name' and 'dftTasks' for each item.
        """
        itemData = []
        for idx in range(self.lo_items.count()):
            w = self.lo_items.itemAt(idx)
            widget = w.widget()
            if widget:
                if isinstance(widget, DefaultPresetScenesItem):
                    sdata = {
                        "name": widget.name(),
                        "dftTasks": widget.dftTasks(),
                    }
                    itemData.append(sdata)

        return itemData


class DefaultPresetScenesItem(QWidget):
    """Widget representing a single default preset scenefile item.
    
    Allows configuring which preset scenefile should be used as default
    based on entity/department/task rules.
    
    Attributes:
        origin: Parent widget
        core: PrismCore instance
        drag_start_pos: Starting position for drag operations
        removed (Signal): Emitted when item is removed
        signalItemDropped (Signal): Emitted when item is dropped for reordering
    """

    removed = Signal(object)
    signalItemDropped = Signal(object)

    def __init__(self, origin: Any) -> None:
        """Initialize DefaultPresetScenesItem widget.
        
        Args:
            origin: Parent widget.
        """
        super(DefaultPresetScenesItem, self).__init__()
        self.origin = origin
        self.core = self.origin.core
        self.drag_start_pos = None
        self.loadLayout()
        self.setDftTasks({
            "entities": ["*"],
            "departments": ["*"],
            "tasks": ["*"],
            "useExpression": False,
            "expression": "# set the variable \"result\" to True or False to decide when the default preset scenefile should get applied.\n# Example:\n#\n# context = core.getScenefileData(core.getCurrentFileName())\n# if context.get(\"department\") == \"rig\":\n#     result = True\n# else:\n#     result = False",
        })

    @err_catcher(name=__name__)
    def loadLayout(self) -> None:
        """Create and arrange UI layout.
        
        Initializes all widgets including name input, preset selector,
        default task configuration, and removal button.
        """
        self.l_reorder = QLabel()
        self.l_reorder.setToolTip("Reorder")
        self.e_name = QLineEdit()
        self.e_name.setPlaceholderText("Preset Scenefile")
        self.e_name.setToolTip("Preset Scenefile")
        self.l_default = QLabel("Default for:")
        self.l_defaultEntity = QLabel()
        self.l_defaultEntity.setWordWrap(True)
        self.b_editDft = QToolButton()
        self.b_editDft.clicked.connect(self.editDefaultsClicked)
        self.b_editDft.setToolTip("Select for which tasks this preset will be used as a default...")
        iconPath = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "edit.png"
        )
        icon = self.core.media.getColoredIcon(iconPath)
        self.b_editDft.setIcon(icon)
        self.b_presets = QToolButton()
        self.b_presets.setToolTip("Select available preset...")
        self.b_presets.clicked.connect(self.showPresets)

        iconPath = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "reorder.png"
        )
        icon = self.core.media.getColoredIcon(iconPath)
        self.l_reorder.setPixmap(icon.pixmap(20, 20))
        self.b_presets.setArrowType(Qt.DownArrow)

        self.b_remove = QToolButton()
        self.b_remove.clicked.connect(lambda: self.removed.emit(self))

        self.lo_dft = QHBoxLayout()
        self.lo_dft.addWidget(self.l_default)
        self.lo_dft.addWidget(self.l_defaultEntity)
        self.lo_dft.addWidget(self.b_editDft)
        self.lo_dft.addStretch()
        self.lo_dft.setContentsMargins(0, 0, 0, 0)

        self.lo_main = QHBoxLayout()
        self.lo_main.setContentsMargins(0, 0, 0, 0)
        self.setLayout(self.lo_main)
        self.lo_main.addWidget(self.l_reorder)

        self.lo_main.addWidget(self.e_name, 10)
        self.lo_main.addWidget(self.b_presets)
        self.lo_main.addLayout(self.lo_dft, 20)
        
        self.lo_main.addWidget(self.b_remove)

        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "delete.png"
        )
        icon = self.core.media.getColoredIcon(path)
        self.b_remove.setIcon(icon)
        self.b_remove.setIconSize(QSize(20, 20))
        self.b_remove.setToolTip("Delete")
        if self.core.appPlugin.pluginName != "Standalone":
            self.b_remove.setStyleSheet(
                "QWidget{padding: 0; border-width: 0px;background-color: transparent} QWidget:hover{border-width: 1px; }"
            )

    @err_catcher(name=__name__)
    def editDefaultsClicked(self) -> None:
        """Open dialog to edit default task settings.
        
        Creates and displays DefaultTasksWindow dialog for configuring
        which entities, departments, and tasks this preset applies to.
        """
        self.dlg_defaults = DefaultTasksWindow(self)
        self.dlg_defaults.signalSaved.connect(self.setDftTasks)
        self.dlg_defaults.show()

    @err_catcher(name=__name__)
    def showPresets(self) -> None:
        """Display menu of available preset scenefiles.
        
        Queries core for available preset scenefiles and shows them in a
        hierarchical menu organized by folders. Selecting a preset sets
        it as this item's name.
        """
        pos = QCursor.pos()
        emp = QMenu(self)
        scenes = self.core.entities.getPresetScenes()
        dirMenus = {}
        for scene in sorted(scenes, key=lambda x: os.path.basename(x["label"]).lower()):
            folders = scene["label"].split("/")
            curPath = ""
            for idx, folder in enumerate(folders):
                if idx == (len(folders) - 1):
                    empAct = QAction(folder, self)
                    empAct.triggered.connect(
                        lambda y=None, fname=scene: self.e_name.setText(fname["label"])
                    )
                    dirMenus.get(curPath, emp).addAction(empAct)
                else:
                    curMenu = dirMenus.get(curPath, emp)
                    curPath = os.path.join(curPath, folder)
                    if curPath not in dirMenus:
                        dirMenus[curPath] = QMenu(folder, self)
                        curMenu.addMenu(dirMenus[curPath])

        if not emp.isEmpty():
            emp.exec_(pos)

    @err_catcher(name=__name__)
    def name(self) -> str:
        """Get the preset scenefile name.
        
        Returns:
            Preset scenefile name.
        """
        return self.e_name.text()

    @err_catcher(name=__name__)
    def setName(self, name: str) -> None:
        """Set the preset scenefile name.
        
        Args:
            name: Name to set for the preset scenefile.
        """
        return self.e_name.setText(name)

    @err_catcher(name=__name__)
    def dftTasks(self) -> Dict[str, Any]:
        """Get default task configuration.
        
        Returns:
            Dictionary containing entities, departments, tasks lists,
            and optional expression settings.
        """
        return self._dftTasks

    @err_catcher(name=__name__)
    def setDftTasks(self, tasks: Dict[str, Any]) -> None:
        """Set default task configuration and update display.
        
        Updates the internal task configuration and refreshes the display label
        to show which entities, departments, and tasks this preset applies to.
        
        Args:
            tasks: Dictionary containing 'entities', 'departments', 'tasks' lists,
                and optional 'useExpression' and 'expression' fields.
        """
        self._dftTasks = tasks
        display_data = self.core.projects._get_default_task_scope_display(self._dftTasks)
        self.l_defaultEntity.setText(display_data["label"])
        self.l_defaultEntity.setToolTip(display_data["tooltip"])

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """Handle mouse move for drag operation.
        
        Args:
            event: Mouse move event.
        """
        if self.drag_start_pos is not None:
            # While left button is clicked the widget will move along with the mouse
            self.move(self.pos() + event.pos() - self.drag_start_pos)
        super(DefaultPresetScenesItem, self).mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """Handle mouse release to complete drag operation.
        
        Args:
            event: Mouse release event.
        """
        if self.drag_start_pos is None:
            return

        self.setCursor(Qt.ArrowCursor)
        super(DefaultPresetScenesItem, self).mouseReleaseEvent(event)
        if (self.pos() + self.drag_start_pos) != QCursor.pos():
            self.signalItemDropped.emit(self)
        self.drag_start_pos = None

    @err_catcher(name=__name__)
    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Handle mouse press to initiate drag operation.
        
        When left button is pressed, changes cursor to closed hand and records
        starting position for drag-and-drop reordering.
        
        Args:
            event: Mouse press event.
        """
        if event.button() == Qt.LeftButton:
            self.setCursor(Qt.ClosedHandCursor)
            self.drag_start_pos = event.pos()
            self.raise_()

        super(DefaultPresetScenesItem, self).mousePressEvent(event)


class DefaultTasksWindow(QDialog):

    signalSaved = Signal(object)

    def __init__(self, origin: Any) -> None:
        """Initialize DefaultTasksWindow.
        
        Args:
            origin: Parent widget
        """
        super(DefaultTasksWindow, self).__init__()
        self.origin = origin
        self.core = self.origin.core
        self.core.parentWindow(self, parent=origin)

        self.setupUi()
        self.loadData()

    @err_catcher(name=__name__)
    def sizeHint(self) -> QSize:
        """Return size hint for dialog.
        
        Returns:
            QSize(800, 200)
        """
        return QSize(800, 200)

    @err_catcher(name=__name__)
    def setupUi(self) -> None:
        """Set up the EditTasksDlg UI with entity, department, task fields and expression."""
        self.setWindowTitle("Edit Tasks - %s" % self.origin.name())
        self.lo_main = QVBoxLayout()
        self.setLayout(self.lo_main)

        self.lo_widgets = QGridLayout()
        self.l_entities = QLabel("Entities:")
        self.e_entities = QLineEdit()
        self.e_entities.setToolTip("Comma separated list of entities, e.g. \"asset:char/John, shot:seq1-shot010\", use \"*\" to select entities using a wildcard")
        self.b_entities = QToolButton()
        self.b_entities.setArrowType(Qt.DownArrow)
        self.b_entities.setToolTip("Select entities...")
        self.b_entities.clicked.connect(self.onEntitiesClicked)
        iconPath = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "help.png"
        )
        icon = self.core.media.getColoredIcon(iconPath)
        pixmap = icon.pixmap(20, 20)
        self.l_previewEntity = HelpLabel(self)
        self.l_previewEntity.setPixmap(pixmap)
        self.l_previewEntity.setMouseTracking(True)
        self.l_previewEntity.getToolTip = self.getEntityToolTip

        self.l_departments = QLabel("Departments:")
        self.e_departments = QLineEdit()
        self.e_departments.setToolTip("Comma separated list of department names, e.g. \"anm, fx\", use \"*\" to select departments using a wildcard")
        self.b_departments = QToolButton()
        self.b_departments.setArrowType(Qt.DownArrow)
        self.b_departments.setToolTip("Select departments")
        self.b_departments.clicked.connect(self.onDepartmentsClicked)
        self.l_previewDepartment = HelpLabel(self)
        self.l_previewDepartment.setPixmap(pixmap)
        self.l_previewDepartment.setMouseTracking(True)
        self.l_previewDepartment.getToolTip = self.getDepartmentToolTip

        self.l_tasks = QLabel("Tasks:")
        self.e_tasks = QLineEdit()
        self.e_tasks.setToolTip("Comma separated list of task names, e.g. \"Animation, Lighting\", use \"*\" to select tasks using a wildcard")
        self.b_tasks = QToolButton()
        self.b_tasks.setArrowType(Qt.DownArrow)
        self.b_tasks.setToolTip("Select tasks")
        self.b_tasks.clicked.connect(self.onTasksClicked)
        self.l_previewTasks = HelpLabel(self)
        self.l_previewTasks.setPixmap(pixmap)
        self.l_previewTasks.setMouseTracking(True)
        self.l_previewTasks.getToolTip = self.getTaskToolTip

        self.chb_expression = QCheckBox("Python Expression")
        self.chb_expression.toggled.connect(self.expressionToggled)
        self.te_expression = QTextEdit()
        self.te_expression.setVisible(False)

        self.lo_widgets.addWidget(self.l_entities, 0, 0)
        self.lo_widgets.addWidget(self.e_entities, 0, 1)
        self.lo_widgets.addWidget(self.b_entities, 0, 2)
        self.lo_widgets.addWidget(self.l_previewEntity, 0, 3)
        self.lo_widgets.addWidget(self.l_departments, 1, 0)
        self.lo_widgets.addWidget(self.e_departments, 1, 1)
        self.lo_widgets.addWidget(self.b_departments, 1, 2)
        self.lo_widgets.addWidget(self.l_previewDepartment, 1, 3)
        self.lo_widgets.addWidget(self.l_tasks, 2, 0)
        self.lo_widgets.addWidget(self.e_tasks, 2, 1)
        self.lo_widgets.addWidget(self.b_tasks, 2, 2)
        self.lo_widgets.addWidget(self.l_previewTasks, 2, 3)
        self.lo_widgets.addWidget(self.chb_expression, 3, 1, 1, 3)
        self.lo_widgets.addWidget(self.te_expression, 4, 1, 1, 3)

        self.lo_main.addLayout(self.lo_widgets)
        self.lo_main.addStretch()

        self.bb_main = QDialogButtonBox()
        self.bb_main.addButton("Save", QDialogButtonBox.AcceptRole)
        self.bb_main.addButton("Cancel", QDialogButtonBox.RejectRole)

        self.bb_main.accepted.connect(self.onSaveClicked)
        self.bb_main.rejected.connect(self.reject)
        self.lo_main.addWidget(self.bb_main)

    @err_catcher(name=__name__)
    def expressionToggled(self, state: bool) -> None:
        """Toggle expression text editor visibility and resize dialog.
        
        Args:
            state: Whether expression editor should be visible
        """
        self.te_expression.setVisible(state)
        if state:
            self.resize(self.width(), self.height()+200)
        else:
            self.resize(self.width(), 0)

    @property
    def projectEntities(self) -> List[Dict[str, Any]]:
        """Get cached list of all project entities (assets and shots).
        
        Returns:
            List of entity dictionaries
        """
        if not hasattr(self, "_prjEntities"):
            assets = self.core.entities.getAssets()
            shots = self.core.entities.getShots()
            self._prjEntities = assets + shots

        return self._prjEntities

    @err_catcher(name=__name__)
    def getValidEntities(self) -> List[Dict[str, Any]]:
        """Parse entity text with wildcards and return matching entities.
        
        Supports format: "type:name" where type can be asset/shot/* and name supports wildcards.
        
        Returns:
            List of matching entity dictionaries
        """
        entities = [x.strip() for x in self.e_entities.text().split(",")]
        validEntities = []
        prjEntities = self.projectEntities
        addedEntityNames = []
        for entity in entities:
            for prjEntity in prjEntities:
                if entity != "*":
                    entityData = entity.split(":")
                    if entityData[0] != "*" and prjEntity.get("type") != entityData[0]:
                        continue

                    entityName = re.escape(entityData[1]).replace("\\*", ".*")
                    if prjEntity["type"] == "asset":
                        if not re.match("^%s$" % entityName, prjEntity.get("asset_path")):
                            continue

                    elif prjEntity["type"] == "shot":
                        if not re.match("^%s$" % entityName, self.core.entities.getShotName(prjEntity)):
                            continue

                entityName = self.core.entities.getEntityName(prjEntity)
                if entityName not in addedEntityNames:
                    validEntities.append(prjEntity)
                    addedEntityNames.append(entityName)

        return validEntities

    @err_catcher(name=__name__)
    def getEntityToolTip(self) -> str:
        """Generate tooltip showing valid asset and shot names.
        
        Returns:
            Formatted tooltip string with asset and shot lists
        """
        entities = self.getValidEntities()
        tooltip = ""
        entityNames = {"assets": [], "shots": []}
        for entity in entities:
            if entity.get("type") == "asset":
                if entity.get("asset_path"):
                    entityNames["assets"].append(entity["asset_path"])
            elif entity.get("type") == "shot":
                if entity.get("shot"):
                    entityNames["shots"].append(self.core.entities.getShotName(entity))

        tooltip = "Assets:\n"
        for asset in entityNames["assets"]:
            tooltip += asset + "\n"

        tooltip += "\nShots:\n"
        for shot in entityNames["shots"]:
            tooltip += shot + "\n"

        return tooltip

    @err_catcher(name=__name__)
    def onEntitiesClicked(self) -> None:
        """Open entity selection dialog."""
        dlg = EntityDlg(self)
        dlg.entitiesSelected.connect(self.setEntities)
        validEntities = self.getValidEntities()
        if validEntities:
            dlg.w_entities.navigate(validEntities)

        dlg.exec_()

    @err_catcher(name=__name__)
    def setEntities(self, entities: List[Dict[str, Any]]) -> None:
        """Set entity field from selected entities.
        
        Args:
            entities: List of selected entity dictionaries
        """
        entityNames = []
        for entity in entities:
            if entity["type"] == "asset":
                if not entity.get("asset_path"):
                    continue
                
                entityName = "asset:%s" % entity["asset_path"]
            elif entity["type"] == "shot":
                if not entity.get("shot"):
                    continue

                entityName = "shot:%s" % self.core.entities.getShotName(entity)
            
            entityNames.append(entityName)

        entityStr = ", ".join(entityNames)
        self.e_entities.setText(entityStr)

    @err_catcher(name=__name__)
    def getAvailableDepartments(self) -> List[str]:
        """Get all departments from valid entities.
        
        Returns:
            Sorted list of unique department names
        """
        validEntities = self.getValidEntities()
        departments = []
        startTime = time.monotonic()
        with self.core.waitPopup(self.core, "Loading departments...", allowCancel=True, hidden=True, parent=self) as popup:
            for entity in validEntities:
                departments += self.core.entities.getSteps(entity)
                if time.monotonic() - startTime > 2 and not popup.isVisible():
                    popup.show()

                if popup.isVisible():
                    QCoreApplication.processEvents()
                if popup.isCanceled:
                    break

        departments = sorted(set(departments))
        return departments

    @err_catcher(name=__name__)
    def getValidDepartments(self) -> List[str]:
        """Parse department text and return valid matching departments.
        
        Returns:
            List of matching department names
        """
        validDeps = []
        deps = [p.strip() for p in self.e_departments.text().split(",") if p]
        prjDeps = self.getAvailableDepartments()
        for dep in deps:
            for prjDep in prjDeps:
                if dep != "*":
                    depName = re.escape(dep).replace("\\*", ".*")
                    if not re.match("^%s$" % depName, prjDep):
                        continue

                if prjDep not in validDeps:
                    validDeps.append(prjDep)

        return validDeps

    @err_catcher(name=__name__)
    def getDepartmentToolTip(self) -> str:
        """Generate tooltip showing valid department names.
        
        Returns:
            Formatted tooltip string with department list
        """
        deps = self.getValidDepartments()
        tooltip = ""
        for dep in deps:
            tooltip += dep + "\n"

        return tooltip

    @err_catcher(name=__name__)
    def onDepartmentsClicked(self) -> None:
        """Show department selection menu."""
        pos = QCursor.pos()
        menu = QMenu(self)

        deps = self.getAvailableDepartments()
        for dep in deps:
            exp = QAction(dep, self)
            exp.triggered.connect(lambda x=None, d=dep: self.toggleDepartment(d))
            menu.addAction(exp)

        if not menu.isEmpty():
            menu.exec_(pos)

    @err_catcher(name=__name__)
    def toggleDepartment(self, dep: str) -> None:
        """Toggle department selection.
        
        Args:
            dep: Department name to add/remove
        """
        deps = self.getValidDepartments()
        if dep in deps:
            deps.remove(dep)
        else:
            deps.append(dep)

        self.e_departments.setText(", ".join(deps))

    @err_catcher(name=__name__)
    def getAvailableTasks(self) -> List[str]:
        """Get all tasks/categories from valid entities and departments.
        
        Returns:
            Sorted list of unique task names
        """
        validEntities = self.getValidEntities()
        departments = self.getValidDepartments()
        tasks = []
        startTime = time.monotonic()
        with self.core.waitPopup(self.core, "Loading tasks...", allowCancel=True, hidden=True, parent=self) as popup:
            for entity in validEntities:
                for department in departments:
                    tasks += self.core.entities.getCategories(entity, step=department)
                    if time.monotonic() - startTime > 2 and not popup.isVisible():
                        popup.show()

                    if popup.isVisible():
                        QCoreApplication.processEvents()
                    if popup.isCanceled:
                        break

                if popup.isCanceled:
                    break

        tasks = sorted(set(tasks))
        return tasks

    @err_catcher(name=__name__)
    def getValidTasks(self) -> List[str]:
        """Parse task text and return valid matching tasks.
        
        Returns:
            List of matching task names
        """
        validTasks = []
        tasks = [p.strip() for p in self.e_tasks.text().split(",") if p]
        prjTasks = self.getAvailableTasks()
        for task in tasks:
            for prjTask in prjTasks:
                if task != "*":
                    taskName = re.escape(task).replace("\\*", ".*")
                    if not re.match("^%s$" % taskName, prjTask):
                        continue

                if prjTask not in validTasks:
                    validTasks.append(prjTask)

        return validTasks

    @err_catcher(name=__name__)
    def getTaskToolTip(self) -> str:
        """Generate tooltip showing valid task names.
        
        Returns:
            Formatted tooltip string with task list
        """
        tasks = self.getValidTasks()
        tooltip = ""
        for task in tasks:
            tooltip += task + "\n"

        return tooltip

    @err_catcher(name=__name__)
    def onTasksClicked(self) -> None:
        """Show task selection menu."""
        pos = QCursor.pos()
        menu = QMenu(self)

        tasks = self.getAvailableTasks()
        for task in tasks:
            exp = QAction(task, self)
            exp.triggered.connect(lambda x=None, t=task: self.toggleTasks(t))
            menu.addAction(exp)

        if not menu.isEmpty():
            menu.exec_(pos)

    @err_catcher(name=__name__)
    def toggleTasks(self, task: str) -> None:
        """Toggle task selection.
        
        Args:
            task: Task name to add/remove
        """
        tasks = [t.strip() for t in self.e_tasks.text().split(",") if t]
        if task in tasks:
            tasks.remove(task)
        else:
            tasks.append(task)

        self.e_tasks.setText(", ".join(tasks))

    @err_catcher(name=__name__)
    def loadData(self) -> None:
        """Load current task configuration into dialog fields."""
        entities = ", ".join(self.origin.dftTasks()["entities"])
        departments = ", ".join(self.origin.dftTasks()["departments"])
        tasks = ", ".join(self.origin.dftTasks()["tasks"])
        useExpression = self.origin.dftTasks().get("useExpression", False)
        expression = self.origin.dftTasks().get("expression", "")

        self.e_entities.setText(entities)
        self.e_departments.setText(departments)
        self.e_tasks.setText(tasks)
        self.chb_expression.setChecked(useExpression)
        self.te_expression.setPlainText(expression)

    @err_catcher(name=__name__)
    def getData(self) -> Dict[str, Any]:
        """Get task configuration from dialog fields.
        
        Returns:
            Dictionary with entities, departments, tasks, useExpression, expression keys
        """
        data = {}
        data["entities"] = [x.strip() for x in self.e_entities.text().split(",")]
        data["departments"] = [x.strip() for x in self.e_departments.text().split(",")]
        data["tasks"] = [x.strip() for x in self.e_tasks.text().split(",")]
        data["useExpression"] = self.chb_expression.isChecked()
        data["expression"] = self.te_expression.toPlainText()
        return data

    @err_catcher(name=__name__)
    def onSaveClicked(self) -> None:
        """Validate and save task configuration."""
        data = self.getData()
        if data["useExpression"]:
            result = self.core.entities.validateExpression(data["expression"])
            if not result or not result["valid"]:
                msg = "Invalid expression."
                if result and result.get("error"):
                    msg += "\n\n%s" % result["error"]

                self.core.popup(msg)
                return

        self.signalSaved.emit(data)
        self.accept()


class HelpLabel(QLabel):

    signalEntered = Signal(object)

    def __init__(self, parent: Any) -> None:
        """Initialize HelpLabel.
        
        Args:
            parent: Parent widget
        """
        super(HelpLabel, self).__init__()
        self.parent = parent

    def enterEvent(self, event: Any) -> None:
        """Emit signal on mouse enter.
        
        Args:
            event: Enter event
        """
        self.signalEntered.emit(self)

    def mouseMoveEvent(self, event: Any) -> None:
        """Show tooltip on mouse move.
        
        Args:
            event: Mouse event
        """
        QToolTip.showText(QCursor.pos(), self.getToolTip())


class EntityDlg(QDialog):

    entitiesSelected = Signal(object)

    def __init__(self, origin: Any, parent: Optional[QWidget] = None) -> None:
        """Initialize EntityDlg.
        
        Args:
            origin: Origin widget
            parent: Parent dialog. Defaults to None.
        """
        super(EntityDlg, self).__init__()
        self.origin = origin
        self.parentDlg = parent
        self.core = self.origin.core
        self.setupUi()

    @err_catcher(name=__name__)
    def setupUi(self) -> None:
        """Set up entity selection dialog UI with entity widget and buttons."""
        title = "Select entity"

        self.setWindowTitle(title)
        self.core.parentWindow(self, parent=self.parentDlg)

        import EntityWidget
        self.w_entities = EntityWidget.EntityWidget(core=self.core, refresh=True)
        self.w_entities.editEntitiesOnDclick = False
        self.w_entities.getPage("Assets").tw_tree.itemDoubleClicked.connect(self.itemDoubleClicked)
        self.w_entities.getPage("Shots").tw_tree.itemDoubleClicked.connect(self.itemDoubleClicked)
        self.w_entities.getPage("Assets").setSearchVisible(False)
        self.w_entities.getPage("Shots").setSearchVisible(False)

        self.lo_main = QVBoxLayout()
        self.setLayout(self.lo_main)

        self.bb_main = QDialogButtonBox()
        self.bb_main.addButton("Select", QDialogButtonBox.AcceptRole)
        self.bb_main.addButton("Close", QDialogButtonBox.RejectRole)

        self.bb_main.clicked.connect(self.buttonClicked)

        self.lo_main.addWidget(self.w_entities)
        self.lo_main.addWidget(self.bb_main)

    @err_catcher(name=__name__)
    def itemDoubleClicked(self, item: Any, column: int) -> None:
        """Handle entity item double click - trigger selection.
        
        Args:
            item: Tree widget item
            column: Column index
        """
        self.buttonClicked("select")

    @err_catcher(name=__name__)
    def buttonClicked(self, button: Union[str, Any]) -> None:
        """Handle button click - validate and emit selected entities.
        
        Args:
            button: Button object or "select" string
        """
        if button == "select" or button.text() == "Select":
            entities = self.w_entities.getCurrentData(returnOne=False)
            if isinstance(entities, dict):
                entities = [entities]

            validEntities = []
            for entity in entities:
                if entity.get("type", "") not in ["asset", "shot"]:
                    continue

                validEntities.append(entity)

            if not validEntities:
                msg = "Invalid entity selected."
                self.core.popup(msg, parent=self)
                return

            self.entitiesSelected.emit(validEntities)

        self.close()

    @err_catcher(name=__name__)
    def sizeHint(self) -> QSize:
        """Return size hint for entity dialog.
        
        Returns:
            QSize(400, 400)
        """
        return QSize(400, 400)


class DefaultSettingItem(QWidget):
    """Widget representing a default setting with task-based application rules.
    
    Displays a named setting and allows configuring which tasks it applies to.
    
    Attributes:
        core: PrismCore instance
        drag_start_pos: Starting position for drag operations
    """

    def __init__(self, origin: Any, name: Optional[str] = None, dftTasks: Optional[Dict] = None) -> None:
        """Initialize DefaultSettingItem widget.
        
        Args:
            origin: Parent widget containing core reference.
            name: Optional setting name. Defaults to None.
            dftTasks: Optional default task configuration. Defaults to None.
        """
        super(DefaultSettingItem, self).__init__()
        self.core = origin.core
        self.drag_start_pos = None
        self.loadLayout()
        self.setDftTasks(dftTasks)

    @err_catcher(name=__name__)
    def loadLayout(self) -> None:
        """Create and arrange UI layout.
        
        Initializes label for setting name and controls for configuring
        which tasks the setting applies to.
        """
        self.l_default = QLabel("Apply to tasks:")
        self.l_defaultEntity = QLabel()
        self.l_defaultEntity.setWordWrap(True)
        self.b_editDft = QToolButton()
        self.b_editDft.clicked.connect(self.editDefaultsClicked)
        self.b_editDft.setToolTip("Select for which tasks this preset will be used as a default...")
        iconPath = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "edit.png"
        )
        icon = self.core.media.getColoredIcon(iconPath)
        self.b_editDft.setIcon(icon)

        self.lo_dft = QHBoxLayout()
        
        self.lo_dft.addWidget(self.l_default)
        self.lo_dft.addStretch()
        self.lo_dft.addWidget(self.l_defaultEntity)
        self.lo_dft.addWidget(self.b_editDft)
        self.lo_dft.setContentsMargins(0, 0, 0, 0)

        self.lo_main = QHBoxLayout()
        self.lo_main.setContentsMargins(0, 0, 0, 0)
        self.setLayout(self.lo_main)

        self.lo_main.addLayout(self.lo_dft, 20)

    @err_catcher(name=__name__)
    def editDefaultsClicked(self) -> None:
        """Open dialog to edit default task settings.
        
        Creates and displays DefaultTasksWindow dialog for configuring
        which entities, departments, and tasks this setting applies to.
        """
        self.dlg_defaults = DefaultTasksWindow(self)
        self.dlg_defaults.signalSaved.connect(self.setDftTasks)
        self.dlg_defaults.show()

    @err_catcher(name=__name__)
    def name(self) -> str:
        """Get the setting name.
        
        Returns:
            Setting name.
        """
        return "Apply to tasks"

    @err_catcher(name=__name__)
    def dftTasks(self) -> Dict[str, Any]:
        """Get default task configuration.
        
        Returns:
            Dictionary containing entities, departments, tasks lists,
            and optional expression settings.
        """
        return self._dftTasks

    @err_catcher(name=__name__)
    def setDftTasks(self, tasks: Optional[Dict[str, Any]]) -> None:
        """Set default task configuration and update display.
        
        Updates the internal task configuration and refreshes the display label
        to show which entities, departments, and tasks this setting applies to.
        
        Args:
            tasks: Dictionary containing 'entities', 'departments', 'tasks' lists,
                and optional 'useExpression' and 'expression' fields. None uses defaults.
        """
        newDftTasks = {
            "entities": ["*"],
            "departments": ["*"],
            "tasks": ["*"],
            "useExpression": False,
            "expression": "# set the variable \"result\" to True or False to decide when the default preset scenefile should get applied.\n# Example:\n#\n# context = core.getScenefileData(core.getCurrentFileName())\n# if context.get(\"department\") == \"rig\":\n#     result = True\n# else:\n#     result = False",
        }
        newDftTasks.update(tasks or {})

        self._dftTasks = newDftTasks
        display_data = self.core.projects._get_default_task_scope_display(self._dftTasks)
        self.l_defaultEntity.setText(display_data["label"])
        self.l_defaultEntity.setToolTip(display_data["tooltip"])


class ProductTagItem(QWidget):

    removed = Signal(object)
    signalItemDropped = Signal(object)

    def __init__(self, core: Any) -> None:
        """Initialize ProductTagItem.
        
        Args:
            core: PrismCore instance
        """
        super(ProductTagItem, self).__init__()
        self.core = core
        self.drag_start_pos = None
        self.loadLayout()

    @err_catcher(name=__name__)
    def loadLayout(self) -> None:
        """Set up the product tag item layout with product, tags fields and remove button."""
        self.l_product = QLabel("Product:")
        self.e_product = QLineEdit()
        self.e_product.setPlaceholderText("Product name")
        self.e_product.setToolTip("Product name")
        
        self.l_tags = QLabel("Tags:")
        self.e_tags = QLineEdit()
        self.e_tags.setPlaceholderText("Comma separated tags")
        self.e_tags.setToolTip("Comma separated tags")

        self.b_editTags = QToolButton()
        self.b_editTags.setFocusPolicy(Qt.NoFocus)
        self.b_editTags.setArrowType(Qt.DownArrow)
        self.b_editTags.setToolTip("Recommended Tags")
        self.b_editTags.clicked.connect(self.showRecommendedTags)
        if self.core.appPlugin.pluginName != "Standalone":
            self.b_editTags.setStyleSheet(
                "QWidget{padding: 0; border-width: 0px;background-color: transparent} QWidget:hover{border-width: 1px; }"
            )

        self.b_remove = QToolButton()
        self.b_remove.clicked.connect(lambda: self.removed.emit(self))
        
        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "delete.png"
        )
        icon = self.core.media.getColoredIcon(path)
        self.b_remove.setIcon(icon)
        self.b_remove.setIconSize(QSize(20, 20))
        self.b_remove.setToolTip("Delete")
        if self.core.appPlugin.pluginName != "Standalone":
            self.b_remove.setStyleSheet(
                "QWidget{padding: 0; border-width: 0px;background-color: transparent} QWidget:hover{border-width: 1px; }"
            )
        
        self.lo_main = QHBoxLayout()
        self.lo_main.setContentsMargins(0, 0, 0, 0)
        self.setLayout(self.lo_main)
        
        self.lo_main.addWidget(self.l_product)
        self.lo_main.addWidget(self.e_product, 10)
        self.lo_main.addWidget(self.l_tags)
        self.lo_main.addWidget(self.e_tags, 10)
        self.lo_main.addWidget(self.b_editTags)
        self.lo_main.addWidget(self.b_remove)

    @err_catcher(name=__name__)
    def showRecommendedTags(self) -> None:
        """Show menu with recommended product tags.
        
        Displays context menu with tags appropriate for the current context.
        """
        tmenu = QMenu(self)

        tags = self.core.products.getRecommendedTags()
        for tag in tags:
            tAct = QAction(tag, self)
            tAct.triggered.connect(lambda x=None, t=tag: self.toggleTag(t))
            tmenu.addAction(tAct)

        tmenu.exec_(QCursor.pos())

    @err_catcher(name=__name__)
    def toggleTag(self, tag: str) -> None:
        """Toggle a tag in the tag list.
        
        Args:
            tag: Tag string to add or remove
        """
        tags = [t.strip() for t in self.e_tags.text().split(",")]
        if tag in tags:
            tags = [t for t in tags if t != tag]
        else:
            tags.append(tag)

        tags = [t for t in tags if t]
        self.e_tags.setText(", ".join(tags))

    @err_catcher(name=__name__)
    def getProduct(self) -> str:
        """Get product name.
        
        Returns:
            Product name string (stripped)
        """
        return self.e_product.text().strip()

    @err_catcher(name=__name__)
    def setProduct(self, product: str) -> None:
        """Set product name.
        
        Args:
            product: Product name
        """
        self.e_product.setText(product)

    @err_catcher(name=__name__)
    def getTags(self) -> str:
        """Get comma-separated tags.
        
        Returns:
            Tags string (stripped)
        """
        return self.e_tags.text().strip()

    @err_catcher(name=__name__)
    def setTags(self, tags: str) -> None:
        """Set comma-separated tags.
        
        Args:
            tags: Comma-separated tags string
        """
        self.e_tags.setText(tags)

    def mouseMoveEvent(self, event: Any) -> None:
        if self.drag_start_pos is not None:
            self.move(self.pos() + event.pos() - self.drag_start_pos)
        super(ProductTagItem, self).mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: Any) -> None:
        if self.drag_start_pos is None:
            return

        self.setCursor(Qt.ArrowCursor)
        super(ProductTagItem, self).mouseReleaseEvent(event)
        if (self.pos() + self.drag_start_pos) != QCursor.pos():
            self.signalItemDropped.emit(self)
        self.drag_start_pos = None

    @err_catcher(name=__name__)
    def mousePressEvent(self, event: Any) -> None:
        if event.button() == Qt.LeftButton:
            self.setCursor(Qt.ClosedHandCursor)
            self.drag_start_pos = event.pos()
            self.raise_()

        super(ProductTagItem, self).mousePressEvent(event)


class ProductTagsDlg(QDialog):
    """Dialog for managing project-wide product tags.
    
    Allows users to define tags for different product types that can be used
    for organization and filtering throughout the project.
    
    Attributes:
        parentDlg: Parent dialog
        core: PrismCore instance
        items (List): List of ProductTagItem widgets
    """

    def __init__(self, core: Any, parent: Optional[QWidget] = None) -> None:
        """Initialize ProductTagsDlg dialog.
        
        Args:
            core: PrismCore instance.
            parent: Optional parent widget. Defaults to None.
        """
        super(ProductTagsDlg, self).__init__()
        self.parentDlg = parent
        self.core = core
        self.items = []
        self.setupUi()
        self.loadTags()

    @err_catcher(name=__name__)
    def setupUi(self) -> None:
        """Create and arrange UI layout.
        
        Initializes all widgets including header label, add button,
        items layout, and dialog buttons.
        """
        title = "Product Tags"

        self.setWindowTitle(title)
        self.core.parentWindow(self, parent=self.parentDlg)

        self.lo_main = QVBoxLayout()
        self.setLayout(self.lo_main)

        # Header label
        self.l_header = QLabel("Project wide product tags:")
        self.lo_main.addWidget(self.l_header)

        # Add button widget
        self.w_add = QWidget()
        self.b_add = QToolButton()
        self.lo_add = QHBoxLayout()
        self.w_add.setLayout(self.lo_add)
        self.lo_add.addStretch()
        self.lo_add.addWidget(self.b_add)

        path = os.path.join(
            self.core.prismRoot, "Scripts", "UserInterfacesPrism", "add.png"
        )
        icon = self.core.media.getColoredIcon(path)
        self.b_add.setIcon(icon)
        self.b_add.setIconSize(QSize(20, 20))
        self.b_add.setToolTip("Add Product Tag")
        self.b_add.clicked.connect(self.addItem)
        if self.core.appPlugin.pluginName != "Standalone":
            self.b_add.setStyleSheet(
                "QWidget{padding: 0; border-width: 0px;background-color: transparent} QWidget:hover{border-width: 1px; }"
            )

        # Items layout
        self.lo_items = QVBoxLayout()
        
        self.lo_main.addLayout(self.lo_items)
        self.lo_main.addWidget(self.w_add)
        self.lo_main.addStretch()

        self.bb_main = QDialogButtonBox()
        self.bb_main.addButton("Save", QDialogButtonBox.AcceptRole)
        self.bb_main.addButton("Cancel", QDialogButtonBox.RejectRole)

        self.bb_main.clicked.connect(self.buttonClicked)
        self.lo_main.addWidget(self.bb_main)

    @err_catcher(name=__name__)
    def loadTags(self, tags: Optional[Dict[str, List[str]]] = None) -> None:
        """Load and display project product tags.
        
        Retrieves product tags from core and creates ProductTagItem
        widgets for each product-tag combination.
        """
        if tags is None:
            tags = self.core.products.getProjectProductTags()
        self.clearItems()
        if tags:
            for product, tagList in tags.items():
                tagsStr = ", ".join(tagList) if isinstance(tagList, list) else tagList
                self.addItem(product=product, tags=tagsStr)

    @err_catcher(name=__name__)
    def addItem(self, product: Optional[str] = None, tags: Optional[str] = None) -> Any:
        """Add new product tag item.
        
        Creates a new ProductTagItem widget and adds it to the layout.
        
        Args:
            product: Optional product name. Defaults to None.
            tags: Optional comma-separated tag string. Defaults to None.
            
        Returns:
            The created ProductTagItem widget.
        """
        item = ProductTagItem(self.core)
        self.items.append(item)
        item.removed.connect(self.removeItem)
        item.signalItemDropped.connect(self.itemDropped)
        
        if product:
            item.setProduct(product)
        
        if tags:
            item.setTags(tags)
        
        self.lo_items.addWidget(item)
        return item

    @err_catcher(name=__name__)
    def itemDropped(self, item: ProductTagItem) -> None:
        pos = QCursor.pos()
        targetItem = None
        for tagItem in self.items:
            if tagItem == item:
                continue

            rect = tagItem.geometry()
            itemPos = tagItem.parent().mapFromGlobal(pos)
            if rect.contains(itemPos):
                targetItem = tagItem

        if targetItem:
            itemIdx = self.lo_items.indexOf(item)
            targetIdx = self.lo_items.indexOf(targetItem)
            entries = list(self.getTags().items())
            movedItem = entries.pop(itemIdx)
            entries.insert(targetIdx, movedItem)
            self.loadTags(dict(entries))
        else:
            widgets = [
                self.lo_items.itemAt(idx).widget()
                for idx in range(self.lo_items.count())
                if self.lo_items.itemAt(idx).widget()
            ]
            for idx, widget in enumerate(
                sorted(widgets, key=lambda current: current.pos().y())
            ):
                self.lo_items.takeAt(self.lo_items.indexOf(widget))
                self.lo_items.insertWidget(idx, widget)

    @err_catcher(name=__name__)
    def removeItem(self, item: Any) -> None:
        """Remove product tag item.
        
        Removes the specified item from the items list and UI layout.
        
        Args:
            item: ProductTagItem to remove.
        """
        self.items.remove(item)
        idx = self.lo_items.indexOf(item)
        if idx != -1:
            w = self.lo_items.takeAt(idx)
            if w.widget():
                w.widget().deleteLater()

    @err_catcher(name=__name__)
    def clearItems(self) -> None:
        """Clear all product tag items.
        
        Removes and deletes all ProductTagItem widgets from the layout
        and clears the items list.
        """
        for idx in reversed(range(self.lo_items.count())):
            item = self.lo_items.takeAt(idx)
            w = item.widget()
            if w:
                w.setVisible(False)
                w.deleteLater()
        
        self.items = []

    @err_catcher(name=__name__)
    def getTags(self) -> Dict[str, List[str]]:
        """Get all product tags from items.
        
        Collects product names and their associated tags from all items.
        
        Returns:
            Dictionary mapping product names to lists of tag strings.
        """
        tagsDict = {}
        for idx in range(self.lo_items.count()):
            item = self.lo_items.itemAt(idx).widget()
            if not isinstance(item, ProductTagItem):
                continue

            product = item.getProduct()
            tags = item.getTags()
            if product:
                tagList = [t.strip() for t in tags.split(",") if t.strip()]
                tagsDict[product] = tagList
        return tagsDict

    @err_catcher(name=__name__)
    def buttonClicked(self, button: Any) -> None:
        """Handle dialog button clicks.
        
        Saves product tags to core when Save is clicked, then closes dialog.
        
        Args:
            button: The button that was clicked.
        """
        if button == "save" or button.text() == "Save":
            productTags = self.getTags()
            self.core.products.setProjectProductTags(productTags)

        self.close()

    @err_catcher(name=__name__)
    def sizeHint(self) -> QSize:
        """Provide preferred dialog size.
        
        Returns:
            Preferred size of 600x400 pixels.
        """
        return QSize(600, 400)


class CreateOtioDlg(QDialog):
    """Dialog for creating an OTIO timeline product from a collection of shots.

    Lets the user pick a target entity, a product name, the timeline FPS,
    and optionally a media identifier whose latest version is used as the
    clip source for each shot.  On acceptance the timeline is built and
    saved as a new product version via MediaManager.saveOtioAsProduct.

    Attributes:
        core: PrismCore instance.
        shots (List[Dict]): Shot entity dicts to include in the timeline.
        entity (Dict): Target entity for saving the product.
    """

    def __init__(self, core: Any, shots: Optional[List] = None, entity: Optional[Dict] = None, parent: Optional[QWidget] = None) -> None:
        """Initialize CreateOtioDlg.

        Args:
            core: PrismCore instance.
            shots: Shot entity dicts to include. Defaults to empty list.
            entity: Initial target entity. Defaults to None.
            parent: Parent widget. Defaults to None.
        """
        QDialog.__init__(self)
        self.core = core
        self.shots = shots or []
        self.entity = {}
        self.core.parentWindow(self, parent=parent)
        self.setupUi()
        self.connectEvents()
        if entity:
            self.setEntity(entity)

    @err_catcher(name=__name__)
    def sizeHint(self) -> QSize:
        """Provide preferred dialog size.

        Returns:
            QSize of 500x250.
        """
        return QSize(500, 250)

    @err_catcher(name=__name__)
    def setupUi(self) -> None:
        """Build the dialog UI."""
        self.setWindowTitle("Create OTIO...")

        self.lo_main = QVBoxLayout(self)
        self.w_settings = QWidget()
        self.lo_settings = QGridLayout(self.w_settings)

        row = 0

        # Target entity selector
        self.l_entity = QLabel("Target Entity:")
        self.w_entity = QWidget()
        self.lo_entity = QHBoxLayout(self.w_entity)
        self.lo_entity.setContentsMargins(0, 0, 0, 0)
        self.w_entity.setCursor(Qt.PointingHandCursor)
        self.w_entity.mouseReleaseEvent = self.entityMouseClickEvent
        self.l_entityPreview = QLabel()
        self.l_entityName = QLabel("< Click to select entity >")
        self.lo_entity.addWidget(self.l_entityPreview)
        self.lo_entity.addWidget(self.l_entityName)
        self.lo_entity.addStretch()
        self.lo_settings.addWidget(self.l_entity, row, 0)
        self.lo_settings.addWidget(self.w_entity, row, 1)
        row += 1

        # Product name
        self.l_product = QLabel("Product Name:")
        self.e_product = QLineEdit("edit")
        self.lo_settings.addWidget(self.l_product, row, 0)
        self.lo_settings.addWidget(self.e_product, row, 1)
        row += 1

        # Comment
        self.l_comment = QLabel("Comment:")
        self.e_comment = QLineEdit()
        self.e_comment.setPlaceholderText("Optional comment")
        self.lo_settings.addWidget(self.l_comment, row, 0)
        self.lo_settings.addWidget(self.e_comment, row, 1)
        row += 1

        # Add media checkbox
        self.l_addMedia = QLabel("Add Media:")
        self.chk_addMedia = QCheckBox()
        self.lo_settings.addWidget(self.l_addMedia, row, 0)
        self.lo_settings.addWidget(self.chk_addMedia, row, 1)
        row += 1

        # Media identifier (hidden until checkbox is checked)
        self.l_mediaIdentifier = QLabel("Media Identifier:")
        self.cb_mediaIdentifier = QComboBox()
        self.lo_settings.addWidget(self.l_mediaIdentifier, row, 0)
        self.lo_settings.addWidget(self.cb_mediaIdentifier, row, 1)
        self.l_mediaIdentifier.setVisible(False)
        self.cb_mediaIdentifier.setVisible(False)
        row += 1

        # Storage location
        self.l_location = QLabel("Location:")
        self.cb_location = QComboBox()
        locs = self.core.paths.getExportProductBasePaths()
        for loc in list(locs.keys()):
            self.cb_location.addItem(loc)
        self.lo_settings.addWidget(self.l_location, row, 0)
        self.lo_settings.addWidget(self.cb_location, row, 1)
        if len(locs) < 2:
            self.l_location.setVisible(False)
            self.cb_location.setVisible(False)
        row += 1

        self.bb_main = QDialogButtonBox()
        self.b_create = self.bb_main.addButton("Create", QDialogButtonBox.AcceptRole)
        self.bb_main.addButton("Cancel", QDialogButtonBox.RejectRole)
        self.bb_main.accepted.connect(self.createClicked)
        self.bb_main.rejected.connect(self.reject)

        self.lo_main.addWidget(self.w_settings)
        self.lo_main.addStretch()
        self.lo_main.addWidget(self.bb_main)

    @err_catcher(name=__name__)
    def connectEvents(self) -> None:
        """Connect widget signals to slots."""
        self.chk_addMedia.toggled.connect(self.onAddMediaToggled)

    @err_catcher(name=__name__)
    def onAddMediaToggled(self, checked: bool) -> None:
        """Show or hide the media identifier selector when the checkbox changes.

        Args:
            checked: Whether the checkbox is now checked.
        """
        self.l_mediaIdentifier.setVisible(checked)
        self.cb_mediaIdentifier.setVisible(checked)
        if checked:
            self.populateMediaIdentifiers()

    @err_catcher(name=__name__)
    def populateMediaIdentifiers(self) -> None:
        """Populate the media identifier combobox from all selected shots."""
        self.cb_mediaIdentifier.clear()
        identifierNames = set()
        for shot in self.shots:
            idfs = self.core.mediaProducts.getIdentifiersByType(shot)
            for mtype in idfs.values():
                for idf in mtype:
                    name = idf.get("identifier", "")
                    if name:
                        identifierNames.add(name)

        for name in sorted(identifierNames):
            self.cb_mediaIdentifier.addItem(name)

    @err_catcher(name=__name__)
    def entityMouseClickEvent(self, event: QMouseEvent) -> None:
        """Open the entity selection dialog on left-click.

        Args:
            event: Mouse event.
        """
        if event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            if getattr(self, "dlg_entity", None):
                self.dlg_entity.close()
            self.dlg_entity = self.core.getStateManager().entityDlg(self, parent=self)
            self.dlg_entity.w_entities.editEntitiesOnDclick = False
            self.dlg_entity.w_entities.navigate(self.entity)
            self.dlg_entity.entitySelected.connect(lambda x: self.setEntity(x))
            self.dlg_entity.show()

    @err_catcher(name=__name__)
    def setEntity(self, entity: Dict) -> None:
        """Update the displayed entity after the user makes a selection.

        Args:
            entity: Entity dict with at least 'type' key.
        """
        self.entity = entity
        pmap = self.core.entities.getEntityPreview(entity)
        if not pmap:
            pmap = self.core.media.emptyPrvPixmap
        pmap = self.core.media.scalePixmap(pmap, 107, 60, fitIntoBounds=False, crop=True)
        self.l_entityPreview.setPixmap(pmap)
        entityName = self.core.entities.getEntityName(entity)
        entityType = self.entity.get("type", "")
        if "_episode" in entityName:
            enityType = "episode"
        elif "_sequence" in entityName:
            entityType = "sequence"

        entityName = entityName.replace("-_sequence", "").replace("-_episode", "")
        entityName = "%s - %s" % (
            entityType.capitalize(),
            entityName,
        )
        self.l_entityName.setText(entityName)

    @err_catcher(name=__name__)
    def createClicked(self) -> None:
        """Validate inputs and trigger OTIO creation on Accept."""
        if not self.entity.get("type"):
            self.core.popup("Please select a target entity.")
            return

        product = self.e_product.text().strip()
        if not product:
            self.core.popup("Please enter a product name.")
            return

        mediaIdentifier = None
        if self.chk_addMedia.isChecked():
            mediaIdentifier = self.cb_mediaIdentifier.currentText() or None

        location = self.cb_location.currentText()

        comment = self.e_comment.text().strip()

        result = self.core.media.saveOtioAsProduct(
            shots=self.shots,
            entity=self.entity,
            product=product,
            mediaIdentifier=mediaIdentifier,
            location=location,
            comment=comment,
        )

        if result:
            versionPath = result.get("versionPath", "")
            answer = self.core.popupQuestion("OTIO timeline saved successfully.", "Export", buttons=["Open in Product Browser", "Open in Explorer", "Close"], icon=QMessageBox.Information, escapeButton="Close")
            if answer == "Open in Product Browser":
                if self.core.pb and self.core.pb.isVisible():
                    self.core.pb.refreshUI()
                    self.core.pb.raise_()
                    self.core.pb.activateWindow()
                else:
                    self.core.projectBrowser()

                self.core.pb.showTab("Products")
                data = self.core.paths.getCachePathData(versionPath)
                self.core.pb.productBrowser.navigateToVersion(version=data["version"], product=data["product"], entity=data)
            elif answer == "Open in Explorer":
                self.core.openFolder(versionPath)

            self.accept()


class SanityNotificationsDialog(QDialog):
    """Display multiple sanity notifications in a single stacked dialog.

    Shows one notification at a time and allows users to process each item
    sequentially without spawning multiple overlapping popup windows.
    """

    def __init__(
        self,
        core: Any,
        notifications: Optional[List[Dict[str, Any]]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        """Initialize the dialog.

        Args:
            core: PrismCore instance.
            notifications: Notification descriptors to display.
            parent: Optional parent widget.
        """
        super(SanityNotificationsDialog, self).__init__()
        self.core = core
        self.notifications = []
        self.core.parentWindow(self, parent=parent)
        self.setupUi()
        self.setNotifications(notifications or [])

    @err_catcher(name=__name__)
    def sizeHint(self) -> QSize:
        """Provide preferred dialog size.

        Returns:
            Preferred size of 650x360 pixels.
        """
        return QSize(650, 360)

    @err_catcher(name=__name__)
    def setupUi(self) -> None:
        """Build the stacked notification UI."""
        self.setWindowTitle("Prism Scene Notifications")
        icon = self.style().standardIcon(QStyle.SP_MessageBoxInformation)

        self.lo_main = QVBoxLayout(self)

        self.w_header = QWidget()
        self.lo_header = QHBoxLayout(self.w_header)
        self.l_icon = QLabel()
        self.l_icon.setPixmap(icon.pixmap(25, 25))
        self.l_title = QLabel("")
        font = self.l_title.font()
        font.setBold(True)
        font.setPointSize(12)
        self.l_title.setFont(font)
        self.l_title.setWordWrap(True)
        self.l_count = QLabel("")
        self.l_count.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lo_header.addWidget(self.l_icon)
        self.lo_header.addWidget(self.l_title, 1)

        self.sw_notifications = QStackedWidget()

        self.w_footer = QWidget()
        self.lo_footer = QHBoxLayout(self.w_footer)
        self.lo_footer.setContentsMargins(0, 10, 0, 0)
        self.lo_pageButtons = QHBoxLayout()
        self.lo_footer.addLayout(self.lo_pageButtons)
        self.lo_footer.addStretch()
        self.lo_footer.addWidget(self.l_count)
        self.b_skipAll = QPushButton("Skip all")
        self.b_skipAll.clicked.connect(self.reject)
        self.lo_footer.addWidget(self.b_skipAll)

        self.lo_main.addWidget(self.w_header)
        self.lo_main.addWidget(self.sw_notifications)
        self.lo_main.addWidget(self.w_footer)

    @err_catcher(name=__name__)
    def setNotifications(self, notifications: List[Dict[str, Any]]) -> None:
        """Load notifications into the stacked widget.

        Args:
            notifications: Notification descriptors.
        """
        self.notifications = notifications or []
        self.clearNotifications()

        for notification in self.notifications:
            page = self.createNotificationPage(notification)
            self.sw_notifications.addWidget(page)

        if not self.notifications:
            self.close()
            return

        self.b_skipAll.setVisible(len(self.notifications) > 1)
        self.sw_notifications.setCurrentIndex(0)
        self.updateCurrentNotification()

    @err_catcher(name=__name__)
    def clearNotifications(self) -> None:
        """Remove all existing pages from the stacked widget."""
        while self.sw_notifications.count():
            page = self.sw_notifications.widget(0)
            self.sw_notifications.removeWidget(page)
            if page:
                page.deleteLater()

    @err_catcher(name=__name__)
    def createNotificationPage(self, notification: Dict[str, Any]) -> QWidget:
        """Create a single notification page.

        Args:
            notification: Notification descriptor.

        Returns:
            QWidget page.
        """
        page = QWidget()
        layout = QVBoxLayout(page)
        textWidget = QLabel()
        textWidget.setWordWrap(True)
        textWidget.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        textWidget.setOpenExternalLinks(True)
        textWidget.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)

        text = str(notification.get("text", ""))
        if "<a href=" in text or "<br>" in text:
            textWidget.setTextFormat(Qt.RichText)
            textWidget.setText(text)
        else:
            textWidget.setTextFormat(Qt.PlainText)
            textWidget.setText(text)

        textScrollArea = QScrollArea()
        textScrollArea.setWidgetResizable(True)
        textScrollArea.setFrameShape(QFrame.NoFrame)
        textScrollArea.setWidget(textWidget)
        textHeight = textWidget.heightForWidth(self.sizeHint().width())
        textScrollArea.setFixedHeight(min(textHeight, 180))

        layout.addWidget(textScrollArea)

        widget = notification.get("widget")
        if widget:
            widget.setParent(page)
            layout.addWidget(widget)

        layout.addStretch()

        return page

    @err_catcher(name=__name__)
    def clearPageButtons(self) -> None:
        """Remove all page-specific buttons."""
        while self.lo_pageButtons.count():
            item = self.lo_pageButtons.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()

    @err_catcher(name=__name__)
    def updateCurrentNotification(self) -> None:
        """Refresh title, count indicator, and action buttons."""
        if not self.notifications:
            return

        idx = self.sw_notifications.currentIndex()
        total = len(self.notifications)
        notification = self.notifications[idx]

        self.l_title.setText(str(notification.get("title", "Prism")))
        self.l_count.setVisible(total > 1)
        if total > 1:
            self.l_count.setText("%s/%s" % (idx + 1, total))

        self.clearPageButtons()
        buttons = notification.get("buttons") or ["Continue"]
        default = notification.get("default")
        for buttonText in buttons:
            btn = QPushButton(str(buttonText))
            btn.clicked.connect(lambda _checked=False, x=str(buttonText): self.onPageButtonClicked(x))
            if default == buttonText:
                btn.setDefault(True)
                btn.setAutoDefault(True)

            self.lo_pageButtons.addWidget(btn)

    @err_catcher(name=__name__)
    def onPageButtonClicked(self, result: str) -> None:
        """Handle page action and move to the next notification.

        Args:
            result: Clicked button text.
        """
        idx = self.sw_notifications.currentIndex()
        notification = self.notifications[idx]
        callback = notification.get("callback")
        if callback:
            callback(result)

        if idx < len(self.notifications) - 1:
            self.sw_notifications.setCurrentIndex(idx + 1)
            self.updateCurrentNotification()
        else:
            self.accept()

