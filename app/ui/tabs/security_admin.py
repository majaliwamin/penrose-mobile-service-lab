"""Security administration tab."""

import json

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.ui.tabs.quality import QualityWorker


class AdminWorker(QualityWorker):
    """Runs Phase 11 security service calls off the UI thread."""


class SecurityAdminTab(QWidget):
    """Phase 11 local authentication, RBAC, settings, backup and audit workspace."""

    def __init__(self, db_path=None, parent=None):
        super().__init__(parent)
        from app.services.security import SecurityWorkspaceService

        self.service = SecurityWorkspaceService(db_path)
        self.worker = None
        self.token = None
        self.selected_backup = None
        self.permission_buttons = {}
        self.handlers = {
            "auth": self._show_auth,
            "session": self._show_session,
            "logout": self._show_logout,
            "password": self._show_password,
            "users": self._show_users,
            "roles": self._show_roles,
            "settings": self._show_settings,
            "secrets": self._show_secrets,
            "health": self._show_health,
            "backups": self._show_backups,
            "audit": self._show_audit,
            "action": self._show_action,
            "user_action": self._user_action,
            "role_action": self._role_action,
            "setting_action": self._setting_action,
            "backup_action": self._backup_action,
            "restore": self._restore_action,
        }

        root = QVBoxLayout(self)
        safety = QLabel(
            "Phase 11 administration is local-only. Authentication, server-side RBAC and an "
            "append-only audit chain protect security actions. Backups and restores never "
            "modify a device; no IMEI, carrier or stealth tracking exists."
        )
        safety.setWordWrap(True)
        root.addWidget(safety)

        self.status_view = QPlainTextEdit()
        self.status_view.setReadOnly(True)
        self.status_view.setMaximumHeight(90)
        self.status_view.setPlaceholderText("Security action status")
        root.addWidget(self.status_view)

        self.subtabs = QTabWidget()
        root.addWidget(self.subtabs)
        self.subtabs.addTab(self._session_panel(), "Session")
        self.subtabs.addTab(self._access_panel(), "Users & Roles")
        self.subtabs.addTab(self._settings_panel(), "Settings & Health")
        self.subtabs.addTab(self._backup_panel(), "Backups")
        self.subtabs.addTab(self._audit_panel(), "Audit")
        self._apply_permissions()
        self._refresh_status()

    # ---------------------------------------------------------------- panels
    def _add_button(self, layout, label, callback, permission=None):
        """Create an action button and remember its required permission."""
        button = QPushButton(label)
        button.clicked.connect(callback)
        if permission:
            button.setEnabled(False)
            button.setToolTip(f"Requires {permission} permission")
            self.permission_buttons.setdefault(permission, []).append(button)
        layout.addWidget(button)
        return button

    def _session_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        form = QFormLayout()
        self.admin_user_edit = QLineEdit()
        self.admin_pass_edit = QLineEdit()
        self.admin_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.admin_new_pass_edit = QLineEdit()
        self.admin_new_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Username", self.admin_user_edit)
        form.addRow("Password", self.admin_pass_edit)
        form.addRow("New password", self.admin_new_pass_edit)
        layout.addLayout(form)
        actions = QHBoxLayout()
        for label, callback in (
            ("Refresh status", self._refresh_status),
            ("Bootstrap admin", self._bootstrap),
            ("Sign in", self._login),
            ("Sign out", self._logout),
            ("Change password", self._change_password),
        ):
            button = QPushButton(label)
            button.clicked.connect(callback)
            actions.addWidget(button)
        layout.addLayout(actions)
        self.auth_view = QPlainTextEdit()
        self.auth_view.setReadOnly(True)
        layout.addWidget(self.auth_view)
        self.identity_view = QPlainTextEdit()
        self.identity_view.setReadOnly(True)
        self.identity_view.setMaximumHeight(60)
        self.identity_view.setPlaceholderText("Current user and role")
        layout.addWidget(self.identity_view)
        layout.addStretch()
        return panel

    def _access_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.users_table = QTableWidget(0, 5)
        self.users_table.setHorizontalHeaderLabels(
            ["ID", "Username", "Role", "Active", "Last login"]
        )
        self.users_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.users_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.users_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.users_table.itemSelectionChanged.connect(self._user_selected)
        layout.addWidget(self.users_table)

        form = QFormLayout()
        self.new_user_edit = QLineEdit()
        self.new_user_pass_edit = QLineEdit()
        self.new_user_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.new_user_role_combo = QComboBox()
        self.target_role_combo = QComboBox()
        self.target_user_edit = QLineEdit()
        self.target_user_edit.setPlaceholderText("User ID")
        self.reset_user_edit = QLineEdit()
        self.reset_user_edit.setPlaceholderText("User ID")
        self.reset_pass_edit = QLineEdit()
        self.reset_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("New username", self.new_user_edit)
        form.addRow("New password", self.new_user_pass_edit)
        form.addRow("New role", self.new_user_role_combo)
        form.addRow("Target user ID", self.target_user_edit)
        form.addRow("Target role", self.target_role_combo)
        form.addRow("Reset user ID", self.reset_user_edit)
        form.addRow("Reset password", self.reset_pass_edit)
        layout.addLayout(form)

        perm_form = QFormLayout()
        self.perm_role_edit = QLineEdit()
        self.perm_name_edit = QLineEdit()
        self.perm_enabled_check = QCheckBox("Permission enabled")
        self.perm_enabled_check.setChecked(True)
        perm_form.addRow("Role", self.perm_role_edit)
        perm_form.addRow("Permission", self.perm_name_edit)
        perm_form.addRow("", self.perm_enabled_check)
        layout.addLayout(perm_form)

        actions = QHBoxLayout()
        self._add_button(actions, "Refresh users", self._refresh_users, "user.view")
        self._add_button(actions, "Create user", self._create_user, "user.manage")
        self._add_button(actions, "Set role", self._set_role, "user.manage")
        self._add_button(actions, "Disable", lambda: self._set_active(False), "user.manage")
        self._add_button(actions, "Enable", lambda: self._set_active(True), "user.manage")
        self._add_button(actions, "Reset password", self._reset_password, "user.manage")
        self._add_button(actions, "Refresh roles", self._refresh_roles, "user.view")
        self._add_button(actions, "Update permission", self._set_permission, "user.manage")
        layout.addLayout(actions)

        self.roles_view = QPlainTextEdit()
        self.roles_view.setReadOnly(True)
        layout.addWidget(self.roles_view)
        return panel

    def _settings_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        form = QFormLayout()
        self.setting_key_edit = QLineEdit()
        self.setting_value_edit = QLineEdit()
        form.addRow("Setting key", self.setting_key_edit)
        form.addRow("Value", self.setting_value_edit)
        layout.addLayout(form)
        actions = QHBoxLayout()
        self._add_button(actions, "Refresh settings", self._refresh_settings, "settings.view")
        self._add_button(actions, "Update setting", self._set_setting, "settings.write")
        self._add_button(actions, "Secret status", self._refresh_secrets, "settings.view")
        self._add_button(actions, "Health check", self._health, "settings.view")
        self._add_button(actions, "Support bundle", self._support_bundle, "support.bundle")
        layout.addLayout(actions)
        views = QHBoxLayout()
        self.settings_view = QPlainTextEdit()
        self.settings_view.setReadOnly(True)
        self.secrets_view = QPlainTextEdit()
        self.secrets_view.setReadOnly(True)
        self.health_view = QPlainTextEdit()
        self.health_view.setReadOnly(True)
        for view in (self.settings_view, self.secrets_view, self.health_view):
            views.addWidget(view)
        layout.addLayout(views)
        return panel

    def _backup_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.backups_table = QTableWidget(0, 4)
        self.backups_table.setHorizontalHeaderLabels(
            ["ID", "Created", "Status", "DB version"]
        )
        self.backups_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.backups_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.backups_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.backups_table.itemSelectionChanged.connect(self._backup_selected)
        layout.addWidget(self.backups_table)

        form = QFormLayout()
        self.backup_label_edit = QLineEdit()
        self.backup_confirm_check = QCheckBox("I explicitly confirm restore of the selected backup")
        form.addRow("Label", self.backup_label_edit)
        form.addRow("", self.backup_confirm_check)
        layout.addLayout(form)
        actions = QHBoxLayout()
        self._add_button(actions, "Refresh backups", self._refresh_backups, "backup.view")
        self._add_button(actions, "Create backup", self._create_backup, "backup.create")
        self._add_button(actions, "Validate", self._validate_backup, "backup.validate")
        self._add_button(actions, "Restore", self._restore_backup, "backup.restore")
        layout.addLayout(actions)
        self.backup_status_view = QPlainTextEdit()
        self.backup_status_view.setReadOnly(True)
        self.backup_status_view.setMaximumHeight(120)
        layout.addWidget(self.backup_status_view)
        return panel

    def _audit_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        actions = QHBoxLayout()
        self._add_button(actions, "Load recent events", self._audit_events, "audit.view")
        self._add_button(actions, "Verify hash chain", self._verify_audit, "audit.view")
        self._add_button(actions, "Refresh status", self._refresh_status)
        layout.addLayout(actions)
        self.audit_view = QPlainTextEdit()
        self.audit_view.setReadOnly(True)
        layout.addWidget(self.audit_view)
        return panel

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _json(value):
        return json.dumps(value, indent=2, ensure_ascii=False, default=str)

    def _identity(self):
        return self.service.resolve(token=self.token, allow_legacy=False)

    def _apply_permissions(self):
        """Reflect the session's effective permissions in admin controls."""
        identity = None
        try:
            identity = self.service.permissions(token=self.token, allow_legacy=False)
        except PermissionError:
            pass
        perms = set((identity or {}).get("permissions", []))
        for permission, buttons in self.permission_buttons.items():
            for button in buttons:
                button.setEnabled(permission in perms)
        self.identity_view.setPlainText(
            f"Signed in as {identity['actor']} ({identity['role']})"
            if identity else "Session: not authenticated"
        )
        return identity

    def _deny(self, error):
        self.status_view.setPlainText(f"Access denied: {error}")

    def _run(self, method, kwargs, handler):
        if self.worker and self.worker.isRunning():
            self.status_view.setPlainText("A security operation is already running.")
            return
        self.status_view.setPlainText(f"Running {method}…")
        self.worker = AdminWorker(self.service, method, kwargs, handler, self)
        self.worker.completed.connect(self._on_done)
        self.worker.failed.connect(self._on_fail)
        self.worker.start()

    def _run_read(self, method, kwargs, handler):
        try:
            self._identity()
        except PermissionError as exc:
            return self._deny(exc)
        self._run(method, kwargs, handler)

    def _run_admin(self, method, kwargs, handler):
        try:
            identity = self._identity()
        except PermissionError as exc:
            return self._deny(exc)
        options = dict(kwargs)
        options["actor"] = identity["actor"]
        options["actor_role"] = identity["role"]
        self._run(method, options, handler)

    def _int_value(self, text, label):
        try:
            return int(text.strip())
        except (ValueError, AttributeError):
            self.status_view.setPlainText(f"Enter a valid {label}.")
            return None

    def _on_done(self, payload):
        self.handlers[payload["handler"]](payload["result"])

    def _on_fail(self, message):
        if "session is invalid" in str(message).lower() or "authentication is required" in str(message).lower():
            self.token = None
            self._apply_permissions()
        self.status_view.setPlainText(f"Failed: {message}")

    # ---------------------------------------------------------------- refresh
    def _refresh_status(self):
        self._run("auth_status", {}, "auth")

    def _refresh_users(self):
        self._run_read("list_users", {}, "users")

    def _refresh_roles(self):
        self._run_read("list_roles", {}, "roles")

    def _refresh_settings(self):
        self._run_read("list_settings", {}, "settings")

    def _refresh_secrets(self):
        self._run_read("secret_status", {}, "secrets")

    def _health(self):
        self._run_read("health", {}, "health")

    def _refresh_backups(self):
        self._run_read("list_backups", {}, "backups")

    def _audit_events(self):
        self._run_read("audit_events", {"limit": 200}, "audit")

    def _verify_audit(self):
        self._run_read("verify_audit", {}, "audit")

    # ---------------------------------------------------------------- session
    def _bootstrap(self):
        self._run("bootstrap_admin", {
            "username": self.admin_user_edit.text().strip(),
            "password": self.admin_pass_edit.text(),
            "display_name": "Local Administrator",
        }, "session")

    def _login(self):
        self._run("login", {
            "username": self.admin_user_edit.text().strip(),
            "password": self.admin_pass_edit.text(),
        }, "session")

    def _logout(self):
        if not self.token:
            return self.status_view.setPlainText("No active session.")
        self._run("logout", {"token": self.token}, "logout")

    def _change_password(self):
        if not self.token:
            return self.status_view.setPlainText("Sign in before changing a password.")
        self._run("change_password", {
            "token": self.token,
            "current_password": self.admin_pass_edit.text(),
            "new_password": self.admin_new_pass_edit.text(),
        }, "password")

    # ------------------------------------------------------------------ users
    def _create_user(self):
        self._run_admin("create_user", {
            "username": self.new_user_edit.text().strip(),
            "password": self.new_user_pass_edit.text(),
            "role": self.new_user_role_combo.currentText(),
        }, "user_action")

    def _set_role(self):
        user_id = self._int_value(self.target_user_edit.text(), "user ID")
        if user_id is None:
            return
        self._run_admin("set_user_role", {
            "user_id": user_id,
            "new_role": self.target_role_combo.currentText(),
        }, "user_action")

    def _set_active(self, is_active):
        user_id = self._int_value(self.target_user_edit.text(), "user ID")
        if user_id is None:
            return
        self._run_admin("set_user_active", {
            "user_id": user_id, "is_active": is_active,
        }, "user_action")

    def _reset_password(self):
        user_id = self._int_value(self.reset_user_edit.text(), "user ID")
        if user_id is None:
            return
        self._run_admin("reset_user_password", {
            "user_id": user_id,
            "new_password": self.reset_pass_edit.text(),
        }, "user_action")

    def _set_permission(self):
        self._run_admin("set_role_permission", {
            "role": self.perm_role_edit.text().strip(),
            "permission": self.perm_name_edit.text().strip(),
            "enabled": self.perm_enabled_check.isChecked(),
        }, "role_action")

    # --------------------------------------------------------------- settings
    def _set_setting(self):
        raw = self.setting_value_edit.text()
        value = raw
        if raw.lower() == "true":
            value = True
        elif raw.lower() == "false":
            value = False
        elif raw and raw.replace(".", "", 1).isdigit():
            value = float(raw) if "." in raw else int(raw)
        self._run_admin("set_setting", {
            "key": self.setting_key_edit.text().strip(), "value": value,
        }, "setting_action")

    def _support_bundle(self):
        self._run_admin("support_bundle", {}, "setting_action")

    # ---------------------------------------------------------------- backups
    def _create_backup(self):
        self._run_admin("create_backup", {
            "label": self.backup_label_edit.text().strip(),
        }, "backup_action")

    def _validate_backup(self):
        if self.selected_backup is None:
            return self.status_view.setPlainText("Select a backup first.")
        self._run_admin("validate_backup", {
            "backup_id": self.selected_backup,
        }, "backup_action")

    def _restore_backup(self):
        if self.selected_backup is None:
            return self.status_view.setPlainText("Select a backup first.")
        if not self.backup_confirm_check.isChecked():
            return self.status_view.setPlainText(
                "Restore blocked: explicit confirmation is required."
            )
        self._run_admin("restore_backup", {
            "backup_id": self.selected_backup, "confirm": True,
        }, "restore")

    # ----------------------------------------------------------------- events
    def _user_selected(self):
        selected = self.users_table.selectionModel().selectedRows()
        if not selected:
            return
        row = selected[0].row()
        user_id = self.users_table.item(row, 0).text()
        role = self.users_table.item(row, 2).text()
        self.target_user_edit.setText(user_id)
        self.reset_user_edit.setText(user_id)
        index = self.target_role_combo.findText(role)
        if index >= 0:
            self.target_role_combo.setCurrentIndex(index)

    def _backup_selected(self):
        selected = self.backups_table.selectionModel().selectedRows()
        if not selected:
            return
        try:
            self.selected_backup = int(self.backups_table.item(selected[0].row(), 0).text())
        except (ValueError, AttributeError):
            self.selected_backup = None

    def _show_auth(self, result):
        self.auth_view.setPlainText(self._json(result))
        self._apply_permissions()
        self.status_view.setPlainText(f"Authentication status: {result['status']}.")

    def _show_session(self, result):
        self.token = result.get("token") or self.token
        safe = {key: value for key, value in result.items() if key != "token"}
        self.auth_view.setPlainText(self._json(safe))
        self.status_view.setPlainText(
            "Signed in. Session token held in memory only." if result.get("token")
            else self._json(result)
        )
        self._apply_permissions()
        QTimer.singleShot(0, self._refresh_users)
        QTimer.singleShot(0, self._refresh_roles)

    def _show_logout(self, result):
        self.token = None
        self.auth_view.setPlainText(self._json(result))
        self.status_view.setPlainText("Signed out; local session cleared.")
        self._apply_permissions()
        QTimer.singleShot(0, self._refresh_status)

    def _show_password(self, result):
        self.token = None
        self.auth_view.setPlainText(self._json(result))
        self.status_view.setPlainText(
            f"Password changed; {result.get('sessions_invalidated', 0)} session(s) invalidated."
        )
        self._apply_permissions()
        QTimer.singleShot(0, self._refresh_status)

    def _show_users(self, rows):
        self.users_table.setRowCount(0)
        for index, row in enumerate(rows):
            self.users_table.insertRow(index)
            values = [
                row["id"], row["username"], row["role"],
                "yes" if row["is_active"] else "no", row.get("last_login_at") or "never",
            ]
            for column, value in enumerate(values):
                self.users_table.setItem(index, column, QTableWidgetItem(str(value)))
        self.status_view.setPlainText(f"Loaded {len(rows)} local user(s).")

    def _show_roles(self, rows):
        self.roles_view.setPlainText(self._json(rows))
        for combo in (self.new_user_role_combo, self.target_role_combo):
            current = combo.currentText()
            combo.clear()
            combo.addItems([row["role"] for row in rows])
            index = combo.findText(current)
            if index >= 0:
                combo.setCurrentIndex(index)

    def _show_settings(self, rows):
        self.settings_view.setPlainText(self._json(rows))
        self.status_view.setPlainText(f"Loaded {len(rows)} setting(s); secret values stay masked.")

    def _show_secrets(self, rows):
        self.secrets_view.setPlainText(self._json(rows))

    def _show_health(self, data):
        self.health_view.setPlainText(self._json(data))
        self.status_view.setPlainText(f"Deployment readiness: {data['status']}.")

    def _show_backups(self, rows):
        self.backups_table.setRowCount(0)
        for index, row in enumerate(rows):
            self.backups_table.insertRow(index)
            values = [row["id"], row["created_at"], row["status"], row["db_version"]]
            for column, value in enumerate(values):
                self.backups_table.setItem(index, column, QTableWidgetItem(str(value)))
        self.backup_status_view.setPlainText(f"Loaded {len(rows)} backup record(s).")

    def _show_audit(self, data):
        self.audit_view.setPlainText(self._json(data))
        if isinstance(data, dict) and "status" in data:
            self.status_view.setPlainText(f"Audit chain: {data['status']}.")

    def _show_action(self, result):
        self.status_view.setPlainText(self._json(result))

    def _user_action(self, result):
        self._show_action(result)
        QTimer.singleShot(0, self._refresh_users)

    def _role_action(self, result):
        self._show_action(result)
        QTimer.singleShot(0, self._refresh_roles)

    def _setting_action(self, result):
        self._show_action(result)
        QTimer.singleShot(0, self._refresh_settings)

    def _backup_action(self, result):
        self._show_action(result)
        QTimer.singleShot(0, self._refresh_backups)

    def _restore_action(self, result):
        self._show_action(result)
        self.backup_confirm_check.setChecked(False)
        self.token = None
        self.backup_status_view.setPlainText(self._json(result))
        QTimer.singleShot(0, self._refresh_status)
