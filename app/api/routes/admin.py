"""Security administration, authentication and RBAC routes."""

class AdminRoutes:
    """Composable route group; the handler supplies shared helpers."""

    def _get_admin(self, path, query):
        security = self.security
        identity_service = self.identity_client
        if path == "/api/security/capabilities":
            return 200, security.capabilities()
        if path == "/api/auth/status":
            return 200, identity_service.auth_status() if identity_service else security.auth_status()
        if path == "/api/auth/permissions":
            resolver = identity_service or security
            return 200, resolver.permissions(
                token=self._request_token(query=query),
                role=self._query_value(query, "role"),
                actor=self._query_value(query, "actor"),
                allow_legacy=identity_service is None,
            )
        if path == "/api/admin/capabilities":
            self._identity(query=query, permission="settings.view", legacy_enforce=True)
            return 200, security.capabilities()
        if path == "/api/admin/users":
            self._identity(query=query, permission="user.view", legacy_enforce=True)
            return 200, security.list_users()
        if path == "/api/admin/roles":
            self._identity(query=query, permission="user.view", legacy_enforce=True)
            return 200, security.list_roles()
        if path == "/api/admin/settings":
            self._identity(query=query, permission="settings.view", legacy_enforce=True)
            return 200, security.list_settings()
        if path == "/api/admin/secrets":
            self._identity(query=query, permission="settings.view", legacy_enforce=True)
            return 200, security.secret_status()
        if path == "/api/admin/health":
            self._identity(query=query, permission="settings.view", legacy_enforce=True)
            return 200, security.health()
        if path == "/api/admin/audit":
            self._identity(query=query, permission="audit.view", legacy_enforce=True)
            limit = self._query_value(query, "limit")
            return 200, security.audit_events(
                action=self._query_value(query, "action"),
                outcome=self._query_value(query, "outcome"),
                actor=self._query_value(query, "actor"),
                limit=self._as_int(limit, "limit") if limit else 200,
            )
        if path == "/api/admin/audit/verify":
            self._identity(query=query, permission="audit.view", legacy_enforce=True)
            return 200, security.verify_audit()
        if path == "/api/admin/backups":
            self._identity(query=query, permission="backup.view", legacy_enforce=True)
            return 200, security.list_backups()
        return None

    def _post_admin(self, path, body):
        security = self.security
        identity_service = self.identity_client
        if path == "/api/auth/register":
            register = (
                identity_service.register_email
                if identity_service is not None
                else security.register_email_account
            )
            return 202, register(
                username=body.get("username"), email=body.get("email"),
                password=body.get("password"), display_name=body.get("display_name", ""),
            )
        if path == "/api/auth/verify-email":
            verify = (
                identity_service.verify_email
                if identity_service is not None
                else security.verify_email_account
            )
            return 201, verify(
                email=body.get("email"), code=body.get("code")
            )
        if path == "/api/auth/bootstrap":
            return 201, (identity_service or security).bootstrap_admin(
                username=body.get("username"),
                password=body.get("password"),
                display_name=body.get("display_name", "Local Administrator"),
                actor=body.get("actor", "local-user"),
            )
        if path == "/api/auth/login":
            return 200, (identity_service or security).login(body.get("username"), body.get("password"))
        if path == "/api/auth/logout":
            identity = self._identity(body=body)
            token = self._request_token(body)
            return 200, (identity_service or security).logout(
                token, actor=identity["actor"], role=identity["role"]
            )
        if path == "/api/auth/password":
            identity = self._identity(body=body)
            return 200, (identity_service or security).change_password(
                self._request_token(body),
                body.get("current_password"),
                body.get("new_password"),
            )
        if path == "/api/admin/users":
            identity = self._identity(
                body=body, permission="user.manage", legacy_enforce=True
            )
            return 201, security.create_user(
                username=body.get("username"),
                password=body.get("password"),
                role=body.get("role", "technician"),
                display_name=body.get("display_name", ""),
                actor=identity["actor"],
                actor_role=identity["role"],
            )
        if path.startswith("/api/admin/users/") and path.endswith("/role"):
            identity = self._identity(
                body=body, permission="user.manage", legacy_enforce=True
            )
            user_id = self._as_int(path.rsplit("/", 2)[-2], "user_id")
            return 200, security.set_user_role(
                user_id, body.get("new_role"),
                actor=identity["actor"], actor_role=identity["role"],
            )
        if path.startswith("/api/admin/users/") and path.endswith("/status"):
            identity = self._identity(
                body=body, permission="user.manage", legacy_enforce=True
            )
            user_id = self._as_int(path.rsplit("/", 2)[-2], "user_id")
            return 200, security.set_user_active(
                user_id,
                is_active=self._as_bool(body.get("is_active"), "is_active"),
                actor=identity["actor"], actor_role=identity["role"],
            )
        if path.startswith("/api/admin/users/") and path.endswith("/reset-password"):
            identity = self._identity(
                body=body, permission="user.manage", legacy_enforce=True
            )
            user_id = self._as_int(path.rsplit("/", 2)[-2], "user_id")
            return 200, security.reset_user_password(
                user_id, body.get("new_password"),
                actor=identity["actor"], actor_role=identity["role"],
            )
        if path.startswith("/api/admin/roles/") and path.endswith("/permission"):
            identity = self._identity(
                body=body, permission="user.manage", legacy_enforce=True
            )
            role = path.rsplit("/", 2)[-2]
            return 200, security.set_role_permission(
                role, body.get("permission"),
                enabled=self._as_bool(body.get("enabled"), "enabled"),
                actor=identity["actor"], actor_role=identity["role"],
            )
        if path == "/api/admin/settings":
            identity = self._identity(
                body=body, permission="settings.write", legacy_enforce=True
            )
            return 200, security.set_setting(
                body.get("key"), body.get("value"),
                actor=identity["actor"], actor_role=identity["role"],
            )
        if path == "/api/admin/support-bundle":
            identity = self._identity(
                body=body, permission="support.bundle", legacy_enforce=True
            )
            return 201, security.support_bundle(
                actor=identity["actor"], actor_role=identity["role"]
            )
        if path == "/api/admin/backups":
            identity = self._identity(
                body=body, permission="backup.create", legacy_enforce=True
            )
            return 201, security.create_backup(
                label=body.get("label", ""),
                actor=identity["actor"], actor_role=identity["role"],
            )
        if path.startswith("/api/admin/backups/") and path.endswith("/validate"):
            identity = self._identity(
                body=body, permission="backup.validate", legacy_enforce=True
            )
            backup_id = self._as_int(path.rsplit("/", 2)[-2], "backup_id")
            return 200, security.validate_backup(
                backup_id, actor=identity["actor"], actor_role=identity["role"]
            )
        if path.startswith("/api/admin/backups/") and path.endswith("/restore"):
            identity = self._identity(
                body=body, permission="backup.restore", legacy_enforce=True
            )
            backup_id = self._as_int(path.rsplit("/", 2)[-2], "backup_id")
            return 200, security.restore_backup(
                backup_id,
                confirm=self._as_bool(body.get("confirm", False), "confirm"),
                actor=identity["actor"], actor_role=identity["role"],
            )
        return None
