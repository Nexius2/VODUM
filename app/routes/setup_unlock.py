from flask import redirect, render_template, request, session, url_for

from core.portal_rate_limit import portal_request_allowed
from core.setup_unlock import SESSION_KEY, setup_code, setup_code_matches
from web.helpers import get_db
from web.security import get_client_ip


def register(app):
    @app.route("/setup/unlock", methods=["GET", "POST"])
    def setup_unlock():
        """Ask internet visitors for the first-run code before the wizard."""
        setup_code()
        error = None
        if request.method == "POST":
            if not portal_request_allowed(get_db(), "setup_unlock", get_client_ip(), limit=10):
                error = "setup_unlock_locked"
            elif setup_code_matches(request.form.get("code")):
                session[SESSION_KEY] = True
                return redirect(url_for("setup_wizard_page"))
            else:
                error = "setup_unlock_invalid"
        return render_template("setup/unlock.html", error=error), (400 if error else 200)
