# SPDX-FileCopyrightText: 2023 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Implements the support view for ZenodoRDM."""

import mimetypes
import re
from base64 import b64encode
from collections import OrderedDict

from flask import (
    Blueprint,
    current_app,
    redirect,
    render_template,
    request,
)
from flask.views import MethodView
from flask_login import current_user
from invenio_accounts.captcha import is_altcha_enabled, verify_altcha_payload
from invenio_accounts.sessions import _extract_info_from_useragent
from invenio_i18n import _
from marshmallow import ValidationError
from requests.exceptions import RequestException
from werkzeug.utils import cached_property
from zammad_py import ZammadAPI

from .schema import SupportFormSchema

DOI_REGEX = re.compile(r"^(?:doi:\s*)?(10\.\d{4,9}/\S+)$", re.IGNORECASE)
RECORD_ID_REGEX = re.compile(r"^\d+$")
URL_REGEX = re.compile(r"^https?://\S+$", re.IGNORECASE)
# A host and path without the scheme, e.g. "zenodo.org/records/123".
SCHEMELESS_URL_REGEX = re.compile(r"^(?:www\.)?[\w-]+(?:\.[\w-]+)+/\S*$")


def record_link_url(value, site_url):
    """Return a URL for a record link entered by a user, or None.

    Accepts a full URL, a DOI (with or without the "doi:" prefix), a record
    id or a URL without its scheme.
    """
    value = value.strip()
    if URL_REGEX.match(value):
        return value
    doi = DOI_REGEX.match(value)
    if doi:
        return f"https://doi.org/{doi.group(1)}"
    if RECORD_ID_REGEX.match(value):
        return f"{site_url.rstrip('/')}/records/{value}"
    if SCHEMELESS_URL_REGEX.match(value):
        return f"https://{value}"
    return None


class ZenodoSupport(MethodView):
    """Zenodo support view."""

    def __init__(self):
        """Constructor."""
        self.template = "zenodo_rdm/support.html"
        self.support_form_schema = SupportFormSchema()
        self.client = ZammadAPI(
            url=current_app.config["SUPPORT_ZAMMAD_ENDPOINT"],
            http_token=current_app.config["SUPPORT_ZAMMAD_HTTPTOKEN"],
        )

    def get(self):
        """Renders the support template."""
        valid_referrer = current_app.config["SUPPORT_VALID_REFERRER"]
        blocked_ref = request.args.get("ref", "")
        has_valid_ref = bool(re.fullmatch(r"[0-9a-f]{32}", blocked_ref))
        if valid_referrer is not None and request.referrer != valid_referrer:
            if not has_valid_ref:
                return redirect(valid_referrer)
        # Blocked users coming from the 403 page can't log in,
        # so no need to show the login box
        hide_login = has_valid_ref

        user_agent = _extract_info_from_useragent(request.headers.get("User-Agent"))
        browser_client = user_agent.get("browser", "") or "Unknown client"
        browser_version = user_agent.get("browser_version", "") or "Unknown version"
        browser_string = browser_client + " " + browser_version
        platform = user_agent.get("os", "")
        system_info = {"browser": browser_string, "platform": platform}

        # Form pre-fill from query params
        req_category = request.args.get("category", "")
        initial_values = {
            "category": req_category if req_category in self.categories else "",
            "subject": request.args.get("subject", ""),
            "description": request.args.get("description", ""),
        }
        if blocked_ref:
            initial_values.update(
                {
                    "subject": "Blocked access to Zenodo",
                    "description": (
                        "I believe my access to Zenodo was blocked by mistake.\n"
                        "Please find below the details of the blocked request.\n"
                        f"\nReference ID: {blocked_ref}\n"
                        "\nAdditional context:\n"
                    ),
                }
            )

        return render_template(
            self.template,
            categories=self.categories,
            system_info=system_info,
            initial_values=initial_values,
            hide_login=hide_login,
        )

    def post(self):
        """Receives a form, validates its data and handles it."""
        input_data = {**request.form.to_dict(), "files": request.files.getlist("files")}
        # The ALTCHA payload is not part of the ticket data.
        altcha_payload = input_data.pop("altcha", None)
        data = self.validate_form(input_data)
        # Verified after the schema so that a mistake in the form does not use up
        # the (single-use) solution. Logged-in users already passed ALTCHA to sign up.
        if is_altcha_enabled(current_app) and not current_user.is_authenticated:
            if not verify_altcha_payload(altcha_payload):
                raise ValidationError(
                    {
                        "altcha": [
                            _("Please complete the verification that you are not a robot.")
                        ]
                    }
                )
        try:
            return self.handle_form(data)
        except RequestException:
            # Any error from Zammad being down to badly formatted requests.
            raise Exception(
                "The request could not be sent to the support system due to an internal error."
            )

    def validate_form(self, form_data):
        """Validates form using a schema."""
        return self.support_form_schema.load(form_data)

    def handle_form(self, data):
        """Form controller."""
        customer_id = self.handle_customer(data["email"], data["name"])

        params = {
            "title": data["subject"],
            "group": "Support (1st line)",
            "customer_id": customer_id,
            "sender": "Customer",
            "type": data["category"],
            "article": {
                "subject": data["subject"],
                "body": data["description"],
                "content_type": "text/plain",
                "type": "web",
                "internal": False,
                "sender": "Customer",
                "origin_by_id": customer_id,
            },
        }
        if "files" in data:
            params["article"]["attachments"] = []
            # Limit to max 20 files
            for f in data["files"][:20]:
                params["article"]["attachments"].append(
                    {
                        "filename": f.filename,
                        "data": b64encode(f.stream.read()),
                        "mime-type": mimetypes.guess_type(f.filename)[0]
                        or "application/octet-stream",
                    }
                )

        # Browser info is added as a note.
        if data["sysInfo"]:
            user_agent = _extract_info_from_useragent(request.headers.get("User-Agent"))
            browser_client = user_agent.get("browser", "")
            browser_version = user_agent.get("browser_version", "")
            browser_string = browser_client + " " + browser_version
            platform = user_agent.get("os", "")
            params["article"]["body"] += f"\n\nBrowser: {browser_string} OS: {platform}"

        # The record link is put first, so it is the first thing support sees.
        # When the user gave a DOI or a record id, add a URL to it.
        record_link = (data.get("recordLink") or "").strip()
        if record_link:
            url = record_link_url(
                record_link, current_app.config.get("SITE_UI_URL", "https://zenodo.org")
            )
            if url and url != record_link:
                record_link = f"{record_link} - {url}"
            params["article"]["body"] = (
                f"Record link: {record_link}\n\n{params['article']['body']}"
            )

        new_ticket = self.client.ticket.create(params=params)
        return {
            "message": _(
                "You support request #%(ticket_id)s was created. You will receive a confirmation email shortly."
            )
            % {"ticket_id": new_ticket["id"]},
            "type": self.categories[params["type"]]["title"],
            "subject": params["article"]["subject"],
            "body": params["article"]["body"],
        }

    def find_customer(self, email):
        """Find a customer."""
        customer = None
        page = self.client.user.search(f"email:{email}")
        for u in page:
            if u["email"] == email:
                customer = u
                break
        return customer

    def split_name(self, name):
        """Split name into given and family name."""
        parts = name.strip().split(" ")
        if len(parts) == 1:
            return name.strip(), ""
        elif len(parts) > 1:
            return parts[0], " ".join(parts[1:]).strip()
        else:
            return "", ""

    def create_customer(self, email, name, zenodo_user_id):
        """Create a customer."""
        params = {
            "email": email,
            "roles": ["Customer"],
        }
        if name:
            first_name, last_name = self.split_name(name)
            params["firstname"] = first_name
            params["lastname"] = last_name
        if zenodo_user_id is not None:
            params["zenodo_user"] = zenodo_user_id
        return self.client.user.create(params=params)

    def update_customer(self, customer, email, name, zenodo_user_id):
        """Update a customer."""
        params = {}
        if zenodo_user_id:
            if customer.get("zenodo_user", None) != zenodo_user_id:
                params["zenodo_user"] = zenodo_user_id
        if name:
            firstname, lastname = self.split_name(name)
            if customer["firstname"] != firstname:
                params["firstname"] = firstname
            if customer["lastname"] != lastname:
                params["lastname"] = lastname
        if params:
            customer = self.client.user.update(customer["id"], params=params)
        return customer

    def handle_customer(self, email, name):
        """Create the customer in Zammad."""
        # Set initial parameters
        zenodo_user_id = None
        if current_user.is_authenticated:
            email = current_user.email
            name = current_user.user_profile.get("full_name", "")
            zenodo_user_id = current_user.get_id()
        email = email.lower()
        # TODO: Create or update organisation if not already in Zammad.
        customer = self.find_customer(email)
        if customer is None:
            customer = self.create_customer(email, name, zenodo_user_id)
        else:
            self.update_customer(customer, email, name, zenodo_user_id)

        return customer["id"]

    @cached_property
    def categories(self):
        """Return support issue categories."""
        return OrderedDict(
            (c["key"], c) for c in current_app.config["SUPPORT_ISSUE_CATEGORIES"]
        )


def create_blueprint(app):
    """Register blueprint routes on app."""
    blueprint = Blueprint("zenodo_support", __name__)

    support_endpoint = app.config.get("SUPPORT_ENDPOINT", "/support")
    blueprint.add_url_rule(
        support_endpoint,
        view_func=ZenodoSupport.as_view("index"),
        strict_slashes=False,
    )

    @blueprint.errorhandler(ValidationError)
    def handle_validation_errors(e):
        """Handle Marshmallow validation errors."""
        messages = e.messages
        deserialized = []
        for error_tuple in messages.items():
            field, value = error_tuple
            deserialized.append({"field": field, "messages": value})
        return {"errors": deserialized}, 400

    return blueprint
