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
import logging
import fnmatch
import hashlib
import importlib.util
import inspect
import math
import copy
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Optional, Dict, List, Any, Union, Callable, Tuple

from qtpy.QtCore import *
from qtpy.QtGui import *
from qtpy.QtWidgets import *

from PrismUtils.Decorators import err_catcher


logger = logging.getLogger(__name__)


@dataclass
class ValidationResult:
    status: str
    message: str = ""
    severity: Optional[str] = None
    details: Any = None
    instance: Any = None
    actions: List[str] = field(default_factory=list)
    validator_id: str = ""
    instance_label: str = ""
    source: str = ""
    allow_override: bool = False

    @property
    def success(self):
        return self.status == "passed"


@dataclass
class ValidationContext:
    core: Any
    settings: Dict[str, Any] = field(default_factory=dict)
    scene: Dict[str, Any] = field(default_factory=dict)
    entity: Dict[str, Any] = field(default_factory=dict)
    targets: List[Any] = field(default_factory=list)
    data: Dict[str, Any] = field(default_factory=dict)
    origin: Any = None
    trigger: str = "manual"
    cancelled: bool = False

    def is_cancelled(self):
        return self.cancelled or self.data.get("is_cancelled", lambda: False)()


class FixAction:
    id = ""
    label = ""

    def execute(self, context, result):
        raise NotImplementedError


class Validator:
    id = ""
    label = ""
    description = ""
    order = 50
    applications = ()
    scopes = ("scene",)
    enabled = True
    severity = "error"
    options = {}
    actions = ()
    worker_safe = False

    def is_applicable(self, context):
        return not self.applications or context.core.appPlugin.pluginName in self.applications

    def validate(self, context):
        raise NotImplementedError

    def validate_options(self, options):
        for name, default in self.options.items():
            value = options.get(name, default)
            if default is not None and (
                not isinstance(value, type(default))
                and not (isinstance(default, float) and isinstance(value, (int, float)) and not isinstance(value, bool))
            ):
                raise ValueError("Invalid option type: %s" % name)


@dataclass
class ValidationReport:
    results: List[ValidationResult] = field(default_factory=list)
    cancelled: bool = False
    complete: bool = False
    bypassed: bool = False

    @property
    def passed(self):
        return self.complete and not self.cancelled and not self.bypassed and all(
            result.status in ("passed", "skipped") for result in self.results
        ) and any(result.status == "passed" for result in self.results)

    def can_continue(self, settings):
        if self.cancelled or not self.complete:
            return False
        return not any(
            result.status == "error"
            or (settings.get("blockErrors", True) and result.status == "failed"
                and (result.severity or "error") == "error" and not result.allow_override)
            for result in self.results
        )

    @property
    def has_issues(self):
        return any(result.status in ("failed", "error") for result in self.results)

    @property
    def requires_acknowledgement(self):
        return any(result.status == "failed" and (result.severity or "error") in ("warning", "error")
                   for result in self.results)


def validateSanitySettings(settings):
    """Validate stored settings without importing check files."""
    if not isinstance(settings, dict):
        raise ValueError("Sanity check settings must be a dictionary.")
    if settings.get("schemaVersion", 1) != 1:
        raise ValueError("Unsupported sanity check settings version.")
    for name in ("enabled", "blockErrors"):
        if name in settings and not isinstance(settings[name], bool):
            raise ValueError("%s must be a boolean." % name)
    if settings.get("warningPolicy", "acknowledge") not in ("acknowledge", "continue"):
        raise ValueError("Invalid warning policy.")
    paths = settings.get("searchPaths", [])
    if not isinstance(paths, list) or any(not isinstance(path, str) or not path.strip() for path in paths):
        raise ValueError("Check search paths must be a list of non-empty strings.")
    checks = settings.get("checks", {})
    if not isinstance(checks, dict):
        raise ValueError("Check overrides must be a dictionary keyed by check ID.")
    for check_id, config in checks.items():
        if not isinstance(check_id, str) or not check_id or not isinstance(config, dict):
            raise ValueError("Invalid check override.")
        if "enabled" in config and not isinstance(config["enabled"], bool):
            raise ValueError("%s: enabled must be a boolean." % check_id)
        if config.get("severity", "error") not in ("info", "warning", "error"):
            raise ValueError("%s: invalid severity." % check_id)
        if not isinstance(config.get("options", {}), dict):
            raise ValueError("%s: options must be a dictionary." % check_id)
        applications = config.get("applications", [])
        if not isinstance(applications, list) or any(not isinstance(app, str) for app in applications):
            raise ValueError("%s: applications must be a list of names." % check_id)
    return settings


class ValidationRegistry:
    def __init__(self):
        self.validators = {}
        self.sources = {}
        self.errors = []

    def error(self, message, source="", details=None):
        logger.error("%s%s", message, ("\n" + str(details)) if details else "")
        self.errors.append(ValidationResult("error", message, severity="error", details=details, source=source))

    def register(self, validator, source="plugin"):
        try:
            validator = validator() if inspect.isclass(validator) else validator
            if not isinstance(validator, Validator):
                raise ValueError("Checks must inherit from Validator.")
            if not isinstance(validator.id, str) or not validator.id or not isinstance(validator.label, str) or not validator.label:
                raise ValueError("Checks require a stable ID and label.")
            if validator.id in self.validators:
                raise ValueError("Duplicate validator ID: %s (already registered from %s)" %
                                 (validator.id, self.sources[validator.id]))
            if (not isinstance(validator.order, (int, float)) or not math.isfinite(validator.order)
                    or validator.severity not in ("info", "warning", "error")):
                raise ValueError("Invalid check order or severity: %s" % validator.id)
            action_ids = [action.id for action in validator.actions]
            if any(not isinstance(action, FixAction) or not action.id or not action.label
                   for action in validator.actions) or len(set(action_ids)) != len(action_ids):
                raise ValueError("Invalid or duplicate repair actions: %s" % validator.id)
            self.validators[validator.id] = validator
            self.sources[validator.id] = source
        except Exception:
            self.error("Failed to register sanity check.", source, traceback.format_exc())

    def discover(self, paths, project_path):
        seen = set()
        seen_files = set()
        for path in paths:
            resolved = os.path.expanduser(os.path.expandvars(path))
            if not os.path.isabs(resolved):
                if not project_path:
                    self.error("Cannot resolve project-relative check path: %s" % path, path)
                    continue
                resolved = os.path.join(project_path, resolved)
            resolved = os.path.realpath(resolved)
            key = os.path.normcase(resolved)
            if key in seen:
                continue
            seen.add(key)
            try:
                if not os.path.isdir(resolved):
                    raise ValueError("Check search directory does not exist: %s" % resolved)
                filenames = sorted(os.listdir(resolved), key=str.lower)
                for filename in filenames:
                    if filename.startswith("_") or not filename.endswith(".py"):
                        continue
                    filepath = os.path.join(resolved, filename)
                    if not os.path.isfile(filepath):
                        continue
                    file_key = os.path.normcase(os.path.realpath(filepath))
                    if file_key in seen_files:
                        continue
                    seen_files.add(file_key)
                    module_name = "_prism_sanity_" + hashlib.sha256(
                        os.path.normcase(filepath).encode("utf-8")).hexdigest()
                    try:
                        spec = importlib.util.spec_from_file_location(module_name, filepath)
                        module = importlib.util.module_from_spec(spec)
                        sys.modules[module_name] = module
                        # Read source directly so explicit reloads cannot reuse stale bytecode.
                        with open(filepath, "rb") as stream:
                            exec(compile(stream.read(), filepath, "exec"), module.__dict__)
                        for value in vars(module).values():
                            if (inspect.isclass(value) and value is not Validator
                                    and issubclass(value, Validator) and value.__module__ == module_name):
                                self.register(value, filepath)
                    except Exception:
                        sys.modules.pop(module_name, None)
                        self.error("Failed to load sanity checks: %s" % filepath,
                                   filepath, traceback.format_exc())
            except Exception:
                self.error("Failed to discover sanity checks in %s" % resolved,
                           resolved, traceback.format_exc())


class ValidationRunner:
    """Qt-free runner. Worker checks explicitly promise thread-safe Core access."""

    def __init__(self, registry):
        self.registry = registry
        self.report = ValidationReport(results=list(registry.errors))
        self.current_check = ""

    def _execute(self, validator, context, config):
        try:
            if not validator.is_applicable(context):
                return [ValidationResult("skipped", "Not applicable in this application.", severity="info",
                                         validator_id=validator.id, source=self.registry.sources[validator.id])]
            options = copy.deepcopy(validator.options)
            options.update(copy.deepcopy(config.get("options", {})))
            context.data.setdefault("cache", {})
            check_context = ValidationContext(
                context.core, context.settings, context.scene, context.entity,
                context.targets, dict(context.data, options=options, is_cancelled=context.is_cancelled), context.origin,
                context.trigger, context.cancelled,
            )
            validator.validate_options(options)
            results = validator.validate(check_context)
            if isinstance(results, ValidationResult):
                results = [results]
            if not isinstance(results, (list, tuple)) or not results:
                raise ValueError("A check must return a result or a non-empty list of results.")
            for result in results:
                if (not isinstance(result, ValidationResult)
                        or result.status not in ("passed", "failed", "skipped", "error")
                        or result.severity not in (None, "info", "warning", "error")
                        or not isinstance(result.message, str) or not isinstance(result.instance_label, str)
                        or not isinstance(result.actions, (list, tuple))):
                    raise ValueError("Invalid validation result.")
                if any(action_id not in [action.id for action in validator.actions]
                       for action_id in result.actions):
                    raise ValueError("Result references an unknown repair action.")
                result.validator_id = validator.id
                result.source = self.registry.sources[validator.id]
                if result.status == "failed":
                    result.severity = config.get("severity", result.severity or validator.severity)
                else:
                    result.severity = result.severity or ("error" if result.status == "error" else "info")
            return list(results)
        except Exception:
            details = traceback.format_exc()
            logger.error("Sanity check %s failed:\n%s", validator.id, details)
            return [ValidationResult("error", "Check execution failed: %s" % validator.label, severity="error",
                                     details=details, validator_id=validator.id,
                                     source=self.registry.sources[validator.id])]

    def iterate(self, context, validator_ids=None):
        executor = None
        try:
            overrides = context.settings.get("checks", {})
            for check_id, config in overrides.items():
                if validator_ids is not None and check_id not in validator_ids:
                    continue
                if config.get("enabled", True) and check_id not in self.registry.validators:
                    applications = config.get("applications", [])
                    if applications and context.core.appPlugin.pluginName not in applications:
                        self.report.results.append(ValidationResult(
                            "skipped", "Check belongs to another application.", severity="info",
                            validator_id=check_id))
                        continue
                    self.report.results.append(ValidationResult(
                        "error", "Configured check is unavailable: %s" % check_id, severity="error",
                        validator_id=check_id))
            for validator in sorted(self.registry.validators.values(), key=lambda check: (check.order, check.id)):
                if validator_ids is not None and validator.id not in validator_ids:
                    continue
                if context.cancelled:
                    break
                self.current_check = validator.label
                config = overrides.get(validator.id, {})
                if not config.get("enabled", validator.enabled):
                    self.report.results.append(ValidationResult(
                        "skipped", "Disabled.", severity="info", validator_id=validator.id,
                        source=self.registry.sources[validator.id]))
                    yield None
                    continue
                if validator.worker_safe:
                    if executor is None:
                        executor = ThreadPoolExecutor(max_workers=1)
                    future = executor.submit(self._execute, validator, context, config)
                    while not future.done() and not context.cancelled:
                        yield None
                    if context.cancelled:
                        future.cancel()
                        break
                    results = future.result()
                else:
                    results = self._execute(validator, context, config)
                if context.cancelled:
                    break
                self.report.results.extend(results)
                yield None
            self.report.cancelled = context.cancelled
            self.report.complete = not context.cancelled
        finally:
            if executor:
                executor.shutdown(wait=False)

    def run(self, context):
        try:
            validateSanitySettings(context.settings)
            for _ in self.iterate(context):
                time.sleep(0.01)
        except Exception:
            details = traceback.format_exc()
            logger.error("Validation runner failed:\n%s", details)
            self.report.results.append(ValidationResult("error", "Validation runner failed.",
                                                        severity="error", details=details))
            self.report.complete = True
        return self.report


class SanityChecks(object):
    """Performs sanity checks and validations for project and scene states.
    
    This class runs various checks when opening projects or scenes to ensure
    consistency with project settings. Checks include framerate, resolution,
    framerange, import versions, and restart requirements.
    
    Attributes:
        core: PrismCore instance
        checksToRun (Dict): Dictionary of check categories and their checks
    
    Example:
        ```python
        checks = SanityChecks(core)
        result = checks.runChecks("onSceneOpen")
        if not result["passed"]:
            print("Some checks failed")
        ```
    """

    def __init__(self, core: Any) -> None:
        """Initialize SanityChecks manager.
        
        Args:
            core: PrismCore instance
        """
        self.core = core
        self.lastReport = None
        self._notificationQueue = None
        self.dlg_sanityNotifications = None
        self.checksToRun = {
            "onOpenProjectBrowser": {
                "enabled": True,
                "checks": [
                    {"name": "restartRequired", "function": self.checkRestartRequired}
                ],
            },
            "onOpenStateManager": {
                "enabled": True,
                "checks": [
                    {"name": "restartRequired", "function": self.checkRestartRequired}
                ],
            },
            "onSceneOpen": {
                "enabled": True,
                "checks": [
                    {"name": "checkImportVersions", "function": self.checkImportVersions},
                    {"name": "checkFramerange", "function": self.checkFramerange},
                    {"name": "checkFPS", "function": self.checkFPS},
                    {"name": "checkResolution", "function": self.checkResolution},
                    {
                        "name": "checkSceneBuildingUpdates",
                        "function": self.checkSceneBuildingUpdates,
                    },
                ]
            }
        }

    def getValidationSettings(self, configPath=None):
        settings = self.core.getConfig("sanityChecks", configPath=configPath or self.core.prismIni)
        settings = {} if settings is None else settings
        settings = copy.deepcopy(validateSanitySettings(settings))
        if "searchPaths" not in settings:
            projectPath = self.core.projects.getProjectFolderFromConfigPath(configPath) if configPath else getattr(self.core, "projectPath", None)
            path = self.getProjectCheckPath(projectPath, configPath)
            settings["searchPaths"] = [os.path.relpath(path, projectPath)] if path else []
        return settings

    def getProjectCheckPath(self, projectPath=None, configPath=None):
        if projectPath is None:
            projectPath = self.core.projects.getProjectFolderFromConfigPath(configPath) if configPath else getattr(self.core, "projectPath", None)
        if not isinstance(projectPath, str) or not projectPath:
            return ""
        structure = self.core.getConfig("folder_structure", configPath=configPath) if configPath else None
        pipeline = self.core.projects.getPipelineFolder(projectPath=projectPath, structure=structure)
        return os.path.join(pipeline, "SanityChecks")

    def discoverValidators(self, settings=None, projectPath=None, configPath=None):
        registry = ValidationRegistry()
        settings = self.getValidationSettings() if settings is None else validateSanitySettings(settings)
        for validator in (ValidateSceneFPS, ValidateSceneFrameRange, ValidateSceneResolution,
                          ValidateMissingDependencies, ValidateOutsideDependencies):
            registry.register(validator, "Prism core")
        try:
            result = self.core.callback(name="registerSanityChecks", args=[registry])
            if result is None:
                registry.error("Plugin sanity-check registration did not complete.")
        except Exception:
            registry.error("Failed to register plugin sanity checks.", details=traceback.format_exc())
        projectPath = projectPath if projectPath is not None else getattr(self.core, "projectPath", None)
        default_path = self.getProjectCheckPath(projectPath, configPath)
        paths = []
        for path in settings.get("searchPaths", []):
            resolved = os.path.expanduser(os.path.expandvars(path))
            if not os.path.isabs(resolved) and projectPath:
                resolved = os.path.join(projectPath, resolved)
            if (default_path and os.path.normcase(os.path.realpath(resolved)) == os.path.normcase(os.path.realpath(default_path))
                    and not os.path.exists(resolved)):
                continue
            paths.append(path)
        registry.discover(paths, projectPath)
        return registry

    def createValidationContext(self, settings, origin=None, targets=None, trigger="manual"):
        filename = self.core.getCurrentFileName()
        entity = self.core.getScenefileData(filename) if filename else {}
        globals_data = self.core.getConfig("globals", configPath=self.core.prismIni) or {}
        metadata = self.core.entities.getMetaData(entity) if entity.get("type") in ("asset", "shot") else {}
        data = {"globals": globals_data, "metadata": metadata, "project_config": self.core.prismIni, "cache": {}}
        dependency_ids = ("prism.dependencies.missing", "prism.dependencies.outside_project")
        if any(settings.get("checks", {}).get(check_id, {}).get("enabled", True) for check_id in dependency_ids):
            collect = getattr(self.core.appPlugin, "sm_getExternalFiles", None)
            if collect and origin is not None and os.getenv("PRISM_VALIDATE_EXTERNAL_FILES", "1") == "1":
                external = collect(origin)
                if external is None:
                    raise ValueError("The application did not return dependency data.")
                paths, sources = external
                data["dependencies"] = []
                exists_helper = getattr(self.core.appPlugin, "sm_existExternalAsset", None)
                for index, path in enumerate(paths):
                    path = self.core.fixPath(path)
                    source = str(sources[index]) if index < len(sources) else ""
                    virtual = bool(exists_helper(origin, path)) if exists_helper else False
                    sequence = bool(self.core.media.getFilesFromSequence(path)) if "#" in path or "%0" in path else False
                    data["dependencies"].append((path, source, virtual or sequence))
                data["project_paths"] = [self.core.projectPath]
                if self.core.useLocalFiles:
                    data["project_paths"].append(self.core.localProjectPath)
        return ValidationContext(self.core, settings, {"path": filename}, entity,
                                 targets or [], data, origin, trigger)

    def prepareValidation(self, settings=None, origin=None, targets=None, trigger="manual", legacy=None):
        registry = ValidationRegistry()
        try:
            settings = self.getValidationSettings() if settings is None else validateSanitySettings(settings)
            registry = self.discoverValidators(settings)
            if legacy:
                registry.register(LegacyStateValidator(legacy), "State Manager")
            context = self.createValidationContext(settings, origin, targets, trigger)
        except Exception:
            registry.error("Failed to prepare sanity checks.", details=traceback.format_exc())
            registry.validators.clear()
            registry.sources.clear()
            context = ValidationContext(self.core, {}, origin=origin)
        return ValidationRunner(registry), context

    def runValidation(self, settings=None, origin=None, targets=None, trigger="manual", legacy=None):
        runner, context = self.prepareValidation(settings, origin, targets, trigger, legacy)
        self.lastReport = runner.run(context)
        for result in self.lastReport.results:
            if result.status in ("failed", "error"):
                logger.warning("%s: %s\n%s", result.validator_id, result.message, result.details or "")
        return self.lastReport

    def showValidation(self, origin=None, targets=None, trigger="manual", legacy=None):
        from PrismUtils.ProjectWidgets import SanityValidationDialog

        dialog = SanityValidationDialog(self.core, origin=origin, targets=targets,
                                        trigger=trigger, legacy=legacy, autoStart=trigger != "publish")
        self.dlg_validation = dialog
        if trigger == "manual":
            dialog.show()
            return dialog
        if trigger == "publish":
            return dialog.execPublish() == QDialog.Accepted
        return dialog.exec_() == QDialog.Accepted

    def executeFix(self, registry, context, result, action_id):
        try:
            if context.scene.get("path") != self.core.getCurrentFileName():
                raise ValueError("The scene changed. Run validation again before repairing.")
            if context.data.get("project_config") != self.core.prismIni:
                raise ValueError("The project changed. Run validation again before repairing.")
            validator = registry.validators[result.validator_id]
            action = next(action for action in validator.actions if action.id == action_id)
            if action_id not in result.actions:
                raise ValueError("This action is not available for the finding.")
            undo = getattr(self.core.appPlugin, "sanityCheckUndo", None)
            if undo:
                with undo(context, action.label):
                    action.execute(context, result)
            else:
                action.execute(context, result)
            self.lastReport = None
            return True
        except Exception:
            details = traceback.format_exc()
            logger.error("Sanity repair failed:\n%s", details)
            if self.core.uiAvailable:
                self.core.popup("Sanity check repair failed:\n\n%s" % details)
            return False

    @err_catcher(name=__name__)
    def runChecks(self, category: str, settings: Optional[Dict] = None) -> Dict[str, Any]:
        """Run all checks for a given category.
        
        Args:
            category: Check category (e.g., "onSceneOpen", "onOpenProjectBrowser")
            settings: Optional settings dictionary. Defaults to None.
            
        Returns:
            Dictionary with 'passed' boolean and list of 'checks' results
        """
        settings = settings or {}
        result = {"passed": True, "checks": []}
        if category not in self.checksToRun:
            return result

        if not self.checksToRun[category].get("enabled", True):
            return result

        if category == "onSceneOpen" and not settings.get("accept", False):
            self._notificationQueue = []

        for check in self.checksToRun[category]["checks"]:
            checkResult = check["function"](settings=settings)
            if not checkResult:
                result["passed"] = False

            checkData = {"name": check["name"], "passed": checkResult}
            result["checks"].append(checkData)

        if category == "onSceneOpen":
            self.showQueuedNotifications()

        return result

    @err_catcher(name=__name__)
    def queueOrShowNotification(
        self,
        text: str,
        title: str,
        buttons: List[str],
        default: Optional[str] = None,
        escapeButton: Optional[str] = None,
        widget: Optional[QWidget] = None,
        callback: Optional[Callable[[Any], None]] = None,
    ) -> Optional[Any]:
        """Queue a notification for stacked display or show it immediately.

        Args:
            title: Dialog title.
            text: Message text.
            buttons: Action button labels.
            default: Optional default button label.
            escapeButton: Optional escape button label.
            widget: Optional extra widget to display in the notification.
            callback: Optional callback for clicked button.

        Returns:
            QMessageBox-like dialog when shown immediately, otherwise None.
        """
        notification = {
            "text": text,
            "title": title,
            "buttons": buttons,
            "default": default,
            "escapeButton": escapeButton,
            "widget": widget,
            "callback": callback,
        }

        if self._notificationQueue is not None:
            self._notificationQueue.append(notification)
            return None

        return self.showImmediateNotification(notification)

    @err_catcher(name=__name__)
    def showImmediateNotification(self, notification: Dict[str, Any]) -> Optional[Any]:
        """Show a single notification popup directly.

        Args:
            notification: Notification descriptor.

        Returns:
            Dialog object when shown, otherwise None.
        """
        msg = self.core.popupQuestion(
            notification.get("text", ""),
            title=notification.get("title", "Prism"),
            buttons=notification.get("buttons") or ["Ok"],
            escapeButton=notification.get("escapeButton"),
            default=notification.get("default"),
            widget=notification.get("widget"),
            doExec=False,
        )
        if self.core.isStr(msg):
            return None

        callback = notification.get("callback")
        if callback:
            msg.buttonClicked.connect(callback)

        msg.show()
        return msg

    @err_catcher(name=__name__)
    def showQueuedNotifications(self) -> None:
        """Show queued scene-open sanity notifications as one stacked dialog."""
        notifications = self._notificationQueue or []
        self._notificationQueue = None
        if not notifications:
            return

        qapp = QApplication.instance()
        isGuiThread = qapp and qapp.thread() == QThread.currentThread()
        if "silent" in self.core.prismArgs or not self.core.uiAvailable or not isGuiThread:
            return

        from PrismUtils import ProjectWidgets

        if (
            getattr(self, "dlg_sanityNotifications", None)
            and self.core.isObjectValid(self.dlg_sanityNotifications)
            and self.dlg_sanityNotifications.isVisible()
        ):
            self.dlg_sanityNotifications.close()

        self.dlg_sanityNotifications = ProjectWidgets.SanityNotificationsDialog(
            self.core,
            notifications=notifications,
            parent=getattr(self.core, "messageParent", None),
        )
        self.dlg_sanityNotifications.setModal(False)
        self.dlg_sanityNotifications.show()

    @err_catcher(name=__name__)
    def checkRestartRequired(self, settings: Optional[Dict] = None) -> bool:
        """Check if Prism restart is required.
        
        Args:
            settings: Optional settings with 'quiet' key. Defaults to None.
            
        Returns:
            True if check passed or restart not required, False otherwise
        """
        quiet = (settings or {}).get("quiet", False)
        if self.core.restartRequired and not quiet:
            appName = self.core.appPlugin.pluginName
            if appName == "Standalone":
                appName = "Prism"
            self.core.popup("Please restart %s to use this feature." % appName)

        return not self.core.restartRequired

    @err_catcher(name=__name__)
    def checkImportVersions(self, settings: Optional[Dict[str, Any]] = None) -> None:
        """Check if imported products have newer versions available.
        
        Shows popup if updates are available for State Manager imports.
        
        Args:
            settings: Optional dict with 'accept' and 'value' keys for automation
        """
        settings = settings or {}
        checkImpVersions = self.core.getConfig("globals", "check_import_versions")
        if checkImpVersions is None:
            self.core.setConfig("globals", "check_import_versions", True)
            checkImpVersions = True

        if not checkImpVersions and not settings.get("showSuccess", False):
            return

        if not getattr(self.core, "projectPath", None) or not os.path.exists(
            self.core.prismIni
        ):
            return

        paths = getattr(self.core.appPlugin, "getImportPaths", lambda x: None)(
            self.core
        ) or []
        if not paths and not settings.get("showSuccess", False):
            return

        if isinstance(paths, str):
            paths = eval(paths.replace("\\", "/"))

        paths = [
            [self.core.fixPath(str(x[0])), self.core.fixPath(str(x[1])), x[2] if len(x) > 2 else False] for x in paths
        ]
        if len(paths) == 0 and not settings.get("showSuccess", False):
            return

        msgString = "For the following imports there is a newer version available:\n\n"
        updates = 0
        for pathData in paths:
            path = pathData[0]
            if not os.path.exists(os.path.dirname(path)):
                continue

            entityType = self.core.paths.getEntityTypeFromPath(path)
            if not entityType:
                continue

            curVersionName = self.core.products.getVersionFromFilepath(path) or ""
            if not curVersionName:
                curVersionName = self.core.paths.getCachePathData(path).get("version")
                if curVersionName and os.path.basename(os.path.dirname(path)) == "master":
                    curVersionName = "master"

            ignoreMaster = pathData[2] if len(pathData) > 2 else False
            includeMaster = self.core.products.getUseMaster() and not ignoreMaster
            latestVersion = self.core.products.getLatestVersionFromPath(path, includeMaster=includeMaster)
            if not latestVersion or curVersionName == latestVersion["version"]:
                continue

            latestVersionName = latestVersion["version"]
            if curVersionName == "master":
                curVersionName = self.core.products.getMasterVersionLabel(path)

            if latestVersionName == "master":
                latestVersionName = self.core.products.getMasterVersionLabel(path)

            msgString += "%s\n    current: %s\n    latest: %s\n\n" % (
                pathData[1],
                curVersionName,
                latestVersionName,
            )
            updates += 1

        msgString += "Please update the imports in the State Manager."

        if updates > 0:
            if settings.get("accept", False):
                self.onImportVersionsClicked(settings.get("value", "Update all"))
            else:
                self.queueOrShowNotification(
                    msgString,
                    title="New versions available",
                    buttons=["Update all", "Open State Manager", "Skip"],
                    escapeButton="Skip",
                    default="Skip",
                    callback=self.onImportVersionsClicked,
                )
        elif settings.get("showSuccess", False):
            self.core.popup("All imports are up to date.", title="No updates available", severity="info")

    @err_catcher(name=__name__)
    def onImportVersionsClicked(self, button: Union[str, Any]) -> None:
        """Handle import version check dialog button click.
        
        Args:
            button: Button text string or button object clicked
        """
        if self.core.isStr(button):
            result = button
        else:
            result = button.text()

        if result == "Update all":
            sm = self.core.getStateManager()
            sm.updateAllImportStates()

        elif result == "Open State Manager":
            sm = self.core.stateManager()
            sm.gb_import.setChecked(True)

    @err_catcher(name=__name__)
    def checkSceneBuildingUpdates(
        self, settings: Optional[Dict[str, Any]] = None
    ) -> bool:
        """Check whether the opened scene has actionable scene-building updates."""
        if not self.core.getConfig(
            "sceneBuilding", "checkForUpdatesOnSceneOpen", config="project"
        ):
            return True

        fileName = self.core.getCurrentFileName()
        if not fileName or not self.core.fileInPipeline(fileName):
            return True

        entity = self.core.getScenefileData(fileName)
        department = entity.get("department")
        task = entity.get("task")
        if entity.get("type") not in ["asset", "shot"] or not department or not task:
            return True

        steps, stepContext = self.core.entities.getSceneBuildingStepsWithUpdateData(
            entity, department, task
        )
        updateSteps = [
            step
            for step in steps
            if (step.get("update_data", {}).get("action") or "").lower()
            != "no change"
        ]
        if not updateSteps:
            return True

        self.queueOrShowNotification(
            "%s scene-building step(s) can be updated."
            % len(updateSteps),
            title="Scene-building updates available",
            buttons=["Update Scene...", "Skip"],
            escapeButton="Skip",
            default="Skip",
            callback=lambda button: self.onSceneBuildingUpdatesClicked(
                button, steps, stepContext
            ),
        )
        return False

    @err_catcher(name=__name__)
    def onSceneBuildingUpdatesClicked(
        self,
        button: Union[str, Any],
        steps: List[Dict[str, Any]],
        stepContext: Dict[str, Any],
    ) -> None:
        """Open the rebuild dialog for the scene-open update results."""
        result = button if self.core.isStr(button) else button.text()
        if result != "Update Scene...":
            return

        from ProjectScripts.SceneBrowser import SceneReBuildStepRunDlg

        self.dlg_sceneBuildingUpdates = SceneReBuildStepRunDlg(
            self.core,
            steps,
            stepContext=stepContext,
            parent=getattr(self.core, "messageParent", None),
        )
        self.dlg_sceneBuildingUpdates.setModal(False)
        self.dlg_sceneBuildingUpdates.show()
        self.dlg_sceneBuildingUpdates.raise_()
        self.dlg_sceneBuildingUpdates.activateWindow()

    @err_catcher(name=__name__)
    def checkFramerange(self, settings: Optional[Dict[str, Any]] = None) -> None:
        """Check if scene frame range matches shot/asset frame range.
        
        Shows popup if mismatch detected, offers to update scene.
        
        Args:
            settings: Optional dict with 'accept' and 'value' keys for automation
        """
        settings = settings or {}
        if not getattr(self.core.appPlugin, "hasFrameRange", True):
            return

        checkRange = self.core.getConfig("globals", "checkframeranges")
        if checkRange is None:
            self.core.setConfig("globals", "checkframeranges", True)
            checkRange = True

        if not checkRange:
            return

        if not hasattr(self.core, "projectPath"):
            return

        fileName = self.core.getCurrentFileName()

        fnameData = self.core.getScenefileData(fileName)
        if fnameData.get("type") != "shot":
            return

        if not self.core.fileInPipeline(fileName):
            return

        if "shot" not in fnameData or "sequence" not in fnameData:
            return

        if fnameData["shot"] == "_sequence":
            return

        shotRange = self.core.entities.getShotRange(fnameData)
        if not isinstance(shotRange, list) or len(shotRange) != 2 or shotRange[0] in [None, ""] or shotRange[1] in [None, ""]:
            return

        curRange = self.core.appPlugin.getFrameRange(self.core)
        if curRange[0] is None or curRange[1] is None or (int(curRange[0]) == int(shotRange[0]) and int(curRange[1]) == int(shotRange[1])):
            return

        handleRange = self.core.entities.getShotRange(fnameData, handles=True)
        hasHandles = handleRange != shotRange
        if hasHandles and int(curRange[0]) == int(handleRange[0]) and int(curRange[1]) == int(handleRange[1]):
            return

        handlePolicy = os.getenv("PRISM_FRAMERANGE_CHECK_HANDLES")
        if handlePolicy == "enforce":
            shotRange = handleRange
        elif handlePolicy == "ignore":
            hasHandles = False

        shotName = self.core.entities.getShotName(fnameData)
        msgString = (
            "The framerange of the current scene doesn't match the framerange of the shot:\n\nFramerange of current scene:\n%s - %s\n\nFramerange of shot %s:\n%s - %s"
            % (int(curRange[0]), int(curRange[1]), shotName, shotRange[0], shotRange[1])
        )
        if not handlePolicy and hasHandles:
            msgString += " (%s - %s)" % (handleRange[0], handleRange[1])

        if self.core.forceFramerange:
            self.core.setFrameRange(int(shotRange[0]), int(shotRange[1]))
        else:
            if settings.get("accept", False):
                self.onCheckFramerangeClicked(settings.get("value", "Set shotrange in scene"), shotRange, handleRange)
            else:
                buttons = ["Set shotrange in scene", "Skip"]
                if not handlePolicy and hasHandles:
                    buttons.insert(1, "Set shotrange in scene (with handles)")

                self.queueOrShowNotification(
                    msgString,
                    title="Framerange mismatch",
                    buttons=buttons,
                    escapeButton="Skip",
                    default="Skip",
                    callback=lambda x: self.onCheckFramerangeClicked(x, shotRange, handleRange),
                )

    @err_catcher(name=__name__)
    def onCheckFramerangeClicked(self, button: Union[str, Any], shotRange: Tuple[int, int], handleRange: Optional[Tuple[int, int]] = None) -> None:
        """Handle frame range check dialog button click.
        
        Args:
            button: Button object or result string
            shotRange: Shot frame range (start, end)
            handleRange: Range with handles (start, end). Defaults to None.
        """
        if self.core.isStr(button):
            result = button
        else:
            result = button.text()

        if result == "Set shotrange in scene":
            self.core.setFrameRange(int(shotRange[0]), int(shotRange[1]))
        elif result == "Set shotrange in scene (with handles)":
            self.core.setFrameRange(int(handleRange[0]), int(handleRange[1]))

    @err_catcher(name=__name__)
    def checkFPS(self, settings: Optional[Dict[str, Any]] = None) -> None:
        """Check if scene FPS matches project/entity FPS.
        
        Shows popup if mismatch detected, offers to update scene FPS.
        
        Args:
            settings: Optional dict with 'accept' and 'value' keys for automation
        """
        settings = settings or {}
        forceFPS = self.core.getConfig(
            "globals", "forcefps", configPath=self.core.prismIni
        )
        if not forceFPS and not settings.get("force", False):
            return

        if not getattr(self.core.appPlugin, "hasFrameRange", True):
            return

        if not self.core.fileInPipeline():
            return

        pFps = self.core.getConfig("globals", "fps", configPath=self.core.prismIni)

        fileName = self.core.getCurrentFileName()
        entity = self.core.getScenefileData(fileName)
        metaData = self.core.entities.getMetaData(entity)
        fpsDef = "project"

        if "fps" in metaData:
            fpsDef = "entity"
            pFps = metaData["fps"]["value"]

        if pFps is None:
            return

        pFps = float(pFps)
        curFps = self.core.getFPS()
        if pFps == curFps or curFps is None:
            return

        vInfo = [["FPS of current scene:", str(curFps)], ["FPS of %s" % fpsDef, str(pFps)]]
        lay_info = QGridLayout()

        msgString = "The FPS of the current scene doesn't match the FPS of the %s:" % pFps

        for idx, val in enumerate(vInfo):
            l_infoName = QLabel(val[0] + ":\t")
            l_info = QLabel(val[1])
            lay_info.addWidget(l_infoName, idx, 0)
            lay_info.addWidget(l_info, idx, 1)

        lay_info.addItem(
            QSpacerItem(10, 10, QSizePolicy.Minimum, QSizePolicy.Expanding)
        )
        lay_info.addItem(
            QSpacerItem(10, 10, QSizePolicy.Expanding, QSizePolicy.Minimum), 0, 2
        )

        lay_info.setContentsMargins(0, 10, 0, 10)
        w_info = QWidget()
        w_info.setLayout(lay_info)

        if settings.get("accept", False):
            self.onCheckFpsClicked(settings.get("value", "Set %s FPS in current scene" % fpsDef), pFps)
        else:
            self.queueOrShowNotification(
                msgString,
                title="FPS mismatch",
                buttons=["Set %s FPS in current scene" % fpsDef, "Skip"],
                widget=w_info,
                escapeButton="Skip",
                default="Skip",
                callback=lambda x: self.onCheckFpsClicked(x, pFps),
            )

    @err_catcher(name=__name__)
    def onCheckFpsClicked(self, button: Union[str, Any], projectFps: float) -> None:
        """Handle FPS check dialog button click.
        
        Args:
            button: Button text string or button object clicked
            projectFps: Target FPS to set
        """
        if self.core.isStr(button):
            result = button
        else:
            result = button.text()

        if result == "Set project FPS in current scene" or result == "Set entity FPS in current scene":
            self.core.appPlugin.setFPS(self.core, float(projectFps))

    @err_catcher(name=__name__)
    def checkResolution(self, settings: Optional[Dict[str, Any]] = None) -> None:
        """Check if scene resolution matches project/entity resolution.
        
        Shows popup if mismatch detected, offers to update scene resolution.
        
        Args:
            settings: Optional dict with 'accept' and 'value' keys for automation
        """
        settings = settings or {}
        forceRes = self.core.getConfig(
            "globals", "forceResolution", configPath=self.core.prismIni
        )
        if not forceRes and not settings.get("force", False):
            return

        if not self.core.fileInPipeline():
            return

        fileName = self.core.getCurrentFileName()
        entity = self.core.getScenefileData(fileName)
        metaData = self.core.entities.getMetaData(entity)
        resDef = "project"
        pRes = self.core.getConfig(
            "globals", "resolution", configPath=self.core.prismIni
        )

        resX = None
        resY = None
        if pRes:
            resX = pRes[0]
            resY = pRes[1]

        if "resolution_x" in metaData:
            resDef = "entity"
            try:
                resX = int(metaData["resolution_x"]["value"])
            except:
                pass

        if "resolution_y" in metaData:
            resDef = "entity"
            try:
                resY = int(metaData["resolution_y"]["value"])
            except:
                pass

        if not resX or not resY:
            return

        curRes = self.core.getResolution()
        if not curRes:
            return

        if [resX, resY] == curRes:
            return

        vInfo = [
            ["Resolution of current scene:", "%s x %s" % (curRes[0], curRes[1])],
            ["Resolution of %s" % resDef, "%s x %s" % (resX, resY)],
        ]
        lay_info = QGridLayout()
        msgString = "The resolution of the current scene doesn't match the resolution of the %s:" % resDef

        for idx, val in enumerate(vInfo):
            l_infoName = QLabel(val[0] + ":\t")
            l_info = QLabel(val[1])
            lay_info.addWidget(l_infoName)
            lay_info.addWidget(l_info, idx, 1)

        lay_info.addItem(
            QSpacerItem(10, 10, QSizePolicy.Minimum, QSizePolicy.Expanding)
        )
        lay_info.addItem(
            QSpacerItem(10, 10, QSizePolicy.Expanding, QSizePolicy.Minimum), 0, 2
        )

        lay_info.setContentsMargins(0, 10, 0, 10)
        w_info = QWidget()
        w_info.setLayout(lay_info)

        if hasattr(self, "dlg_res") and self.core.isObjectValid(self.dlg_res) and self.dlg_res.isVisible():
            self.dlg_res.close()

        if settings.get("accept", False):
            self.onCheckResolutionClicked(settings.get("value", "Set %s resolution in current scene" % resDef), [resX, resY])
        else:
            self.dlg_res = self.queueOrShowNotification(
                msgString,
                title="Resolution mismatch",
                buttons=["Set %s resolution in current scene" % resDef, "Skip"],
                widget=w_info,
                escapeButton="Skip",
                default="Skip",
                callback=lambda x: self.onCheckResolutionClicked(x, [resX, resY]),
            )

    @err_catcher(name=__name__)
    def onCheckResolutionClicked(self, button: Union[str, Any], projectResolution: Tuple[int, int]) -> None:
        """Handle resolution check dialog button click.
        
        Args:
            button: Button object or result string
            projectResolution: Resolution tuple (width, height)
        """
        if self.core.isStr(button):
            result = button
        else:
            result = button.text()

        if result == "Set project resolution in current scene" or result == "Set entity resolution in current scene":
            self.core.appPlugin.setResolution(*projectResolution)

    @err_catcher(name=__name__)
    def checkAppVersion(self) -> None:
        """Check if application version is compatible with Prism."""
        fversion = self.core.getConfig(
            "globals", "forceversions", configPath=self.core.prismIni
        )
        if not fversion or self.core.appPlugin.appType == "standalone":
            return

        rversion = self.core.getConfig(
            "globals",
            "%s_version" % self.core.appPlugin.pluginName,
            configPath=self.core.prismIni,
        )
        if rversion is None or rversion == "":
            return

        curVersion = self.core.appPlugin.getAppVersion(self.core)

        if curVersion != rversion:
            msgStr = (
                "You use a different %s version, than configured in your \
current project.\n\nYour current version: %s\nVersion configured in project: %s\n\nPlease use the required %s version to avoid incompatibility problems."
                % (
                    self.core.appPlugin.pluginName,
                    curVersion,
                    rversion,
                    self.core.appPlugin.pluginName,
                ),
            )
            self.core.popup(msgStr)


class SetSceneValue(FixAction):
    def __init__(self, value_type):
        self.value_type = value_type
        self.id = "set_" + value_type
        self.label = "Set scene " + value_type.replace("_", " ")

    def execute(self, context, result):
        expected = result.details["expected"]
        if self.value_type == "fps":
            context.core.appPlugin.setFPS(context.core, float(expected))
        elif self.value_type == "frame_range":
            context.core.setFrameRange(*expected)
        elif self.value_type == "resolution":
            context.core.appPlugin.setResolution(*expected)


class ValidateSceneFPS(Validator):
    id = "prism.scene.fps"
    label = "Scene FPS"
    description = "Compare scene FPS with entity metadata or project FPS."
    order = 10
    options = {"tolerance": 0.001}
    actions = (SetSceneValue("fps"),)

    def validate_options(self, options):
        super(ValidateSceneFPS, self).validate_options(options)
        tolerance = options.get("tolerance", self.options["tolerance"])
        if isinstance(tolerance, bool) or not math.isfinite(tolerance) or tolerance < 0:
            raise ValueError("FPS tolerance must be a finite non-negative number.")

    def validate(self, context):
        if not getattr(context.core.appPlugin, "hasFrameRange", True):
            return ValidationResult("skipped", "The application does not support scene FPS.")
        expected = context.data["metadata"].get("fps", {}).get("value", context.data["globals"].get("fps"))
        if expected is None:
            return ValidationResult("skipped", "No expected FPS is configured.")
        current = context.core.getFPS()
        if current is None:
            return ValidationResult("error", "Unable to read scene FPS.")
        tolerance = context.data["options"]["tolerance"]
        if tolerance < 0:
            raise ValueError("FPS tolerance cannot be negative.")
        expected = float(expected)
        if not math.isfinite(expected) or expected <= 0 or not math.isfinite(float(current)):
            raise ValueError("FPS values must be finite and the expected FPS must be positive.")
        if abs(float(current) - expected) <= tolerance:
            return ValidationResult("passed", "Scene FPS is valid.")
        return ValidationResult("failed", "Scene FPS does not match the configured FPS.",
                                details={"current": current, "expected": expected},
                                actions=["set_fps"])


class ValidateSceneFrameRange(Validator):
    id = "prism.scene.frame_range"
    label = "Scene frame range"
    description = "Compare shot frame ranges, optionally including handles."
    order = 20
    options = {"handles": "either"}
    actions = (SetSceneValue("frame_range"),)

    def validate_options(self, options):
        super(ValidateSceneFrameRange, self).validate_options(options)
        if options.get("handles", "either") not in ("either", "shot", "handles"):
            raise ValueError("Frame-range handles must be either, shot, or handles.")

    def validate(self, context):
        if not getattr(context.core.appPlugin, "hasFrameRange", True):
            return ValidationResult("skipped", "The application does not support frame ranges.")
        if context.entity.get("type") != "shot" or context.entity.get("shot") == "_sequence":
            return ValidationResult("skipped", "The scene does not belong to a shot.")
        policy = os.getenv("PRISM_FRAMERANGE_CHECK_HANDLES") or context.data["options"]["handles"]
        policy = {"enforce": "handles", "ignore": "shot"}.get(policy, policy)
        if policy not in ("either", "shot", "handles"):
            raise ValueError("Frame-range handles must be either, shot, or handles.")
        shot = context.core.entities.getShotRange(context.entity)
        if not isinstance(shot, (list, tuple)) or len(shot) != 2 or any(value in (None, "") for value in shot):
            return ValidationResult("skipped", "No shot frame range is configured.")
        handles = context.core.entities.getShotRange(context.entity, handles=True)
        current = context.core.appPlugin.getFrameRange(context.core)
        if not current or len(current) != 2 or any(value is None for value in current):
            return ValidationResult("error", "Unable to read the scene frame range.")
        shot = list(map(int, shot))
        handles = list(map(int, handles))
        current = list(map(int, current))
        expected = handles if policy == "handles" else shot
        if current == expected or (policy == "either" and current == handles):
            return ValidationResult("passed", "Scene frame range is valid.")
        return ValidationResult("failed", "Scene frame range does not match the shot.",
                                details={"current": current, "expected": expected, "with_handles": handles},
                                actions=["set_frame_range"])


class ValidateSceneResolution(Validator):
    id = "prism.scene.resolution"
    label = "Scene resolution"
    description = "Compare scene resolution with entity metadata or project resolution."
    order = 30
    actions = (SetSceneValue("resolution"),)

    def validate(self, context):
        if not hasattr(context.core.appPlugin, "getResolution"):
            return ValidationResult("skipped", "The application does not support scene resolution.")
        expected = context.data["globals"].get("resolution") or [None, None]
        metadata = context.data["metadata"]
        expected = [metadata.get("resolution_x", {}).get("value", expected[0]),
                    metadata.get("resolution_y", {}).get("value", expected[1])]
        if any(value in (None, "") for value in expected):
            return ValidationResult("skipped", "No expected resolution is configured.")
        expected = list(map(int, expected))
        if any(value <= 0 for value in expected):
            raise ValueError("Expected resolution must be positive.")
        current = context.core.getResolution()
        if not current:
            return ValidationResult("error", "Unable to read scene resolution.")
        if list(current) == expected:
            return ValidationResult("passed", "Scene resolution is valid.")
        return ValidationResult("failed", "Scene resolution does not match the configured resolution.",
                                details={"current": current, "expected": expected},
                                actions=["set_resolution"])


class ValidateMissingDependencies(Validator):
    id = "prism.dependencies.missing"
    label = "Missing dependencies"
    description = "Find scene dependencies which do not exist."
    order = 40
    worker_safe = True
    options = {"exclude": []}

    def validate_options(self, options):
        super(ValidateMissingDependencies, self).validate_options(options)
        if any(not isinstance(pattern, str) for pattern in options.get("exclude", [])):
            raise ValueError("Dependency exclusions must be strings.")

    def validate(self, context):
        if "dependencies" not in context.data:
            return ValidationResult("skipped", "Dependency collection is unavailable or disabled.")
        patterns = context.data["options"]["exclude"]
        if any(not isinstance(pattern, str) for pattern in patterns):
            raise ValueError("Dependency exclusions must be strings.")
        patterns = patterns + [pattern.strip() for pattern in os.getenv(
            "PRISM_IGNORE_EXTERNAL_FILES_NON_EXISTING", "").split(os.pathsep) if pattern.strip()]
        results = []
        for path, source, virtual in context.data["dependencies"]:
            if context.is_cancelled():
                break
            if path == context.scene["path"] or any(fnmatch.fnmatch(path, pattern) for pattern in patterns):
                continue
            if not virtual and not os.path.exists(path):
                results.append(ValidationResult("failed", "Dependency does not exist.", instance=path,
                                                instance_label=path, details=source))
        return results or ValidationResult("passed", "All dependencies exist.")


class ValidateOutsideDependencies(ValidateMissingDependencies):
    id = "prism.dependencies.outside_project"
    label = "Dependencies outside the project"
    description = "Find existing dependencies outside the project and local project folders."
    order = 50
    severity = "warning"

    def validate(self, context):
        if "dependencies" not in context.data:
            return ValidationResult("skipped", "Dependency collection is unavailable or disabled.")
        patterns = context.data["options"]["exclude"]
        if any(not isinstance(pattern, str) for pattern in patterns):
            raise ValueError("Dependency exclusions must be strings.")
        patterns = patterns + [pattern.strip() for pattern in os.getenv(
            "PRISM_IGNORE_EXTERNAL_FILES_OUTSIDE_PROJECT", "").split(os.pathsep) if pattern.strip()]
        roots = [os.path.normcase(os.path.abspath(path)) for path in context.data["project_paths"]]
        results = []
        for path, source, virtual in context.data["dependencies"]:
            if context.is_cancelled():
                break
            if any(fnmatch.fnmatch(path, pattern) for pattern in patterns) or not os.path.exists(path):
                continue
            normalized = os.path.normcase(os.path.abspath(path))
            inside = any(normalized == root or normalized.startswith(root.rstrip(os.sep) + os.sep) for root in roots)
            if not inside:
                results.append(ValidationResult("failed", "Dependency is outside the project.",
                                                severity="warning", instance=path,
                                                instance_label=path, details=source))
        return results or ValidationResult("passed", "All dependencies are inside the project.")


class LegacyStateValidator(Validator):
    id = "prism.states.pre_execute"
    label = "State execution settings"
    description = "Compatibility checks provided by State Manager states."
    order = 100

    def __init__(self, collect):
        self.collect = collect

    def validate(self, context):
        warnings = self.collect()
        if warnings is None:
            return ValidationResult("error", "State checks did not return a result.")
        results = []
        for category, findings in warnings:
            for title, message, severity in findings:
                results.append(ValidationResult(
                    "failed" if severity in (2, 3) else "passed", title,
                    severity="error" if severity == 3 else "warning" if severity == 2 else "info",
                    details=message, instance_label=category, allow_override=True))
        return results or ValidationResult("passed", "State execution settings are valid.")
