def register_routes(app):
    """
    Enregistre toutes les routes de l'application.
    Chaque module expose une fonction register(app).
    """

    from . import (
        about,
        auth,
        backup,
        communications,
        collections,
        dashboard,
        logs,
        media_curation,
        migrations,
        monitoring_api,
        monitoring_overview,
        monitoring_session_actions,
        monitoring_user,
        plex_auth,
        jellyfin_admin_auth,
        portal_admin,
        portal_auth,
        portal_activation,
        portal,
        portal_api,
        public_api,
        servers,
        server_configuration,
        settings,
        setup_wizard,
        setup_unlock,
        subscriptions_page,
        tasks,
        tasks_api,
        users_actions,
        users_detail,
        users_list,
    )

    modules = [
        about,
        auth,
        backup,
        communications,
        collections,
        dashboard,
        logs,
        media_curation,
        migrations,
        monitoring_api,
        monitoring_overview,
        monitoring_session_actions,
        monitoring_user,
        plex_auth,
        jellyfin_admin_auth,
        portal_admin,
        portal_auth,
        portal_activation,
        portal,
        portal_api,
        public_api,
        servers,
        server_configuration,
        settings,
        setup_wizard,
        setup_unlock,
        subscriptions_page,
        tasks,
        tasks_api,
        users_actions,
        users_detail,
        users_list,
    ]

    for module in modules:
        if hasattr(module, "register"):
            module.register(app)
