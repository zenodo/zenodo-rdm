# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""ORCHA metadata extraction resource."""

import re
from datetime import UTC, datetime, timedelta
from functools import wraps
from urllib.parse import quote

import jwt
import marshmallow as ma
import requests
from cryptography.hazmat.primitives import serialization
from flask import (
    Response,
    abort,
    current_app,
    g,
    jsonify,
    request,
    stream_with_context,
    url_for,
)
from flask_resources import (
    JSONDeserializer,
    RequestBodyParser,
    Resource,
    ResourceConfig,
    from_conf,
    request_body_parser,
    request_parser,
    resource_requestctx,
    response_handler,
    route,
)
from invenio_access.permissions import authenticated_user, system_identity
from invenio_base import invenio_url_for
from invenio_drafts_resources.resources.records.errors import DraftNotCreatedError
from invenio_files_rest.errors import InvalidOperationError
from invenio_rdm_records.proxies import current_rdm_records
from invenio_records_resources.resources.errors import ErrorHandlersMixin

from .client import OrchaClient, bearer_headers

_PROXY_SUBPATH = re.compile(r"workflows/[A-Za-z0-9_-]+(/stream)?")


def _dev_mode():
    """Return whether ORCHA is a local instance running with auth off."""
    return bool(current_app.config.get("RDM_ORCHA_DEV_MODE"))


def orcha_enabled():
    """Return if ORCHA is enabled for the current request."""
    enabled = current_app.config.get("RDM_ORCHA_ENABLED", False)
    return enabled() if callable(enabled) else bool(enabled)


def _require_orcha_enabled():
    """Require ORCHA to be enabled."""
    if not orcha_enabled():
        abort(403)


def _orcha_client():
    """Build an ORCHA client from application configuration."""
    config = current_app.config
    if _dev_mode():
        # No key, because a local ORCHA runs with authentication off and this
        # side signs nothing. RDM_ORCHA_URL still applies, since a containerised
        # instance reaches a host-side ORCHA on a different name than localhost.
        return OrchaClient(
            base_url=config.get("RDM_ORCHA_URL") or "http://localhost:8000",
            public_url=config.get("RDM_ORCHA_PUBLIC_URL"),
            ssl_verify=False,
        )

    return OrchaClient(
        key_path=config.get("RDM_ORCHA_KEY_PATH"),
        key_id=config.get("RDM_ORCHA_KID"),
        tenant=config.get("RDM_ORCHA_TENANT"),
        base_url=config.get("RDM_ORCHA_URL"),
        public_url=config.get("RDM_ORCHA_PUBLIC_URL"),
        ssl_verify=config.get("RDM_ORCHA_SSL_VERIFY"),
    )


def _record_file(pid_value, key=None, identity=None):
    """Return a file by PID and optional file key, from the draft or its published record."""
    service = current_rdm_records.records_service
    identity = identity if identity is not None else g.identity
    try:
        record = service.read_draft(identity, pid_value)._record
    except DraftNotCreatedError:
        record = service.read(identity, pid_value)._record

    if not (record.files and record.files.entries):
        raise InvalidOperationError(description="Record has no files")

    file_key = key or next(iter(record.files.entries))
    if file_key not in record.files.entries:
        raise InvalidOperationError(description="Record file does not exist")

    return record, file_key, record.files[file_key]

def _file_checksum(record_file):
    """Return the checksum of a record file, or None if not yet available."""
    object_version = record_file.object_version
    if not object_version or not object_version.file:
        return None
    return object_version.file.checksum

def _authorize_file_access(pid_value, key=None, identity=None):
    """Resolve a draft file and ensure the identity may manage the record."""
    identity = identity if identity is not None else g.identity
    draft, file_key, record_file = _record_file(pid_value, key=key, identity=identity)
    service = current_rdm_records.records_service
    service.require_permission(identity, "manage", record=draft)
    return draft, file_key, record_file

def _signed_download_url(pid_value, orcha, file_key):
    """Build a signed URL for an already-authorized file key."""
    return invenio_url_for(
        "orcha.download_orcha_file",
        pid_value=pid_value,
        key=file_key,
        token=_file_download_token(orcha, pid_value, file_key),
    )

def _file_download_url(pid_value, orcha, key=None, identity=None):
    """Create a signed URL that ORCHA can use to download a draft file."""
    _, file_key, _ = _authorize_file_access(pid_value, key=key, identity=identity)
    return _signed_download_url(pid_value, orcha, file_key)

def _workflow_token(client, workflow_id=None, expiry=timedelta(minutes=30)):
    """Create a token for an ORCHA workflow, or None when ORCHA has auth off."""
    if _dev_mode():
        return None

    return jwt.encode(
        {
            "workflow_id": workflow_id or "*",
            "iss": client.tenant,
            "exp": datetime.now(UTC) + expiry,
        },
        client.private_key,
        algorithm="RS256",
        headers={"kid": client.key_id},
    )


def _file_download_token(client, pid_value, key, expiry=timedelta(minutes=30)):
    """Create a token for downloading a file from the ORCHA route."""
    if _dev_mode():
        return None

    return jwt.encode(
        {
            "scope": "orcha:file-download",
            "pid": pid_value,
            "key": key,
            "iss": client.tenant,
            "exp": datetime.now(UTC) + expiry,
        },
        client.private_key,
        algorithm="RS256",
        headers={"kid": client.key_id},
    )


def _verify_file_download_token(client, pid_value, key):
    """Verify an ORCHA draft file download token."""
    if _dev_mode():
        return

    token = request.args.get("token")
    if not token:
        abort(401)

    private_key = client.private_key
    if isinstance(private_key, str):
        private_key = private_key.encode()

    public_key = serialization.load_pem_private_key(
        private_key, password=None
    ).public_key()

    try:
        claims = jwt.decode(
            token,
            public_key,
            algorithms=["RS256"],
            issuer=client.tenant,
        )
    except jwt.ExpiredSignatureError:
        abort(401)
    except jwt.InvalidTokenError:
        abort(401)

    if (
        claims.get("scope") != "orcha:file-download"
        or claims.get("pid") != pid_value
        or claims.get("key") != key
    ):
        abort(403)


#
# Request parsing
#
class WorkflowRequestSchema(ma.Schema):
    """Body of a request that starts a metadata extraction workflow."""

    class Meta:
        """Ignore keys the endpoint doesn't use."""

        unknown = ma.EXCLUDE

    file_key = ma.fields.String(data_key="fileKey", allow_none=True, load_default=None)


class FeedbackRequestSchema(ma.Schema):
    """Body of a request that rates a workflow suggestion."""

    class Meta:
        """Ignore keys the endpoint doesn't use."""

        unknown = ma.EXCLUDE

    workflow_id = ma.fields.String(
        data_key="workflowId",
        required=True,
        validate=ma.validate.Regexp(r"^[A-Za-z0-9_-]+$"),
    )
    field_path = ma.fields.String(
        data_key="fieldPath", required=True, validate=ma.validate.Length(min=1)
    )
    rating = ma.fields.String(
        required=True, validate=ma.validate.OneOf(["positive", "negative"])
    )
    comment = ma.fields.String(allow_none=True, load_default=None)


class ObjectBodyParser(RequestBodyParser):
    """Parse a JSON request body and load it with an object schema.

    An empty body loads as an empty object, so a request without a body is
    validated like ``{}``. Any other value that isn't a JSON object, such as a
    list or a string, fails the schema with a validation error.
    """

    def __init__(self, schema):
        """Constructor."""
        super().__init__(JSONDeserializer())
        self.schema = schema

    def parse(self):
        """Deserialize the body and load it with the schema."""
        data = super().parse()
        return self.schema().load({} if data is None else data)


class OrchaResourceConfig(ResourceConfig):
    """ORCHA resource configuration."""

    blueprint_name = "orcha"

    routes = {
        "workflow": "/uploads/<pid_value>/orcha",
        "file": "/uploads/<pid_value>/orcha/files/<path:key>",
        "feedback": "/uploads/<pid_value>/orcha/feedback",
        "proxy": "/orcha-proxy/<path:subpath>",
    }

    request_view_args = {
        "pid_value": ma.fields.String(),
        "key": ma.fields.String(),
        "subpath": ma.fields.String(),
    }

    request_workflow_body_parsers = {
        "application/json": ObjectBodyParser(WorkflowRequestSchema),
    }

    request_feedback_body_parsers = {
        "application/json": ObjectBodyParser(FeedbackRequestSchema),
    }


request_view_args = request_parser(from_conf("request_view_args"), location="view_args")

request_workflow_body = request_body_parser(
    parsers=from_conf("request_workflow_body_parsers"),
    default_content_type=from_conf("default_content_type"),
)

request_feedback_body = request_body_parser(
    parsers=from_conf("request_feedback_body_parsers"),
    default_content_type=from_conf("default_content_type"),
)


def require_orcha_enabled(f):
    """Reject the request before parsing it when ORCHA is disabled."""

    @wraps(f)
    def inner(*args, **kwargs):
        _require_orcha_enabled()
        return f(*args, **kwargs)

    return inner


class OrchaResource(ErrorHandlersMixin, Resource):
    """ORCHA metadata extraction resource."""

    def create_url_rules(self):
        """Create the URL rules for the ORCHA resource."""
        routes = self.config.routes
        return [
            route("POST", routes["workflow"], self.get_workflow_stream_url),
            # The file download and the proxy return raw responses (file
            # content, an event stream), so they skip the JSON content
            # negotiation. EventSource asks for ``text/event-stream``.
            route(
                "GET",
                routes["file"],
                self.download_orcha_file,
                apply_decorators=False,
            ),
            route("POST", routes["feedback"], self.send_orcha_feedback),
            route(
                "GET",
                routes["proxy"],
                self.orcha_proxy,
                apply_decorators=False,
            ),
        ]

    @require_orcha_enabled
    @request_view_args
    @request_workflow_body
    @response_handler()
    def get_workflow_stream_url(self):
        """Get an ORCHA workflow stream URL."""
        pid_value = resource_requestctx.view_args["pid_value"]
        if pid_value in {None, "", "null", "undefined"}:
            return {"error": "Draft must be saved before extracting metadata."}, 400

        orcha = _orcha_client()
        file_key = resource_requestctx.data["file_key"]

        try:
            _, file_key, record_file = _authorize_file_access(pid_value, key=file_key)
            payload = {
                "workflow_type": "extract_metadata",
                "user_id": str(g.identity.id),
                "params": {
                    "url": _signed_download_url(pid_value, orcha, file_key),
                    "checksum": _file_checksum(record_file),
                },
            }
            response = orcha.trigger_workflow(payload, _workflow_token(orcha))
            workflow_id = response["public_id"]
            workflow_token = _workflow_token(orcha, workflow_id)

            return (
                {
                    "workflowId": workflow_id,
                    "streamUrl": orcha.stream_url(
                        workflow_id,
                        workflow_token,
                    ),
                    "workflowUrl": url_for(
                        "orcha.orcha_proxy",
                        subpath=f"workflows/{workflow_id}",
                        token=workflow_token,
                    ),
                },
                200,
            )
        except RuntimeError:
            current_app.logger.exception("ORCHA client misconfigured")
            return {"error": "Workflow service misconfigured."}, 500
        except requests.Timeout:
            return {"error": "Workflow service timed out."}, 504
        except requests.ConnectionError:
            return {"error": "Workflow service unavailable."}, 503
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code in {401, 403}:
                return {"error": "Workflow service authorization failed."}, 502
            return {"error": "Failed to trigger workflow"}, 502
        except (KeyError, TypeError, ValueError):
            return {"error": "Invalid response from workflow service."}, 502

    @request_view_args
    def download_orcha_file(self):
        """Download an ORCHA file."""
        pid_value = resource_requestctx.view_args["pid_value"]
        key = resource_requestctx.view_args["key"]
        try:
            orcha = _orcha_client()
            _verify_file_download_token(orcha, pid_value, key)
            _, _, record_file = _record_file(
                pid_value, key=key, identity=system_identity
            )
        except RuntimeError:
            current_app.logger.exception("ORCHA client misconfigured")
            return jsonify({"error": "File download misconfigured."}), 500
        return record_file.object_version.send_file()

    @require_orcha_enabled
    @request_view_args
    @request_feedback_body
    @response_handler()
    def send_orcha_feedback(self):
        """Proxy feedback for a workflow suggestion to ORCHA."""
        pid_value = resource_requestctx.view_args["pid_value"]
        if authenticated_user not in g.identity.provides:
            abort(401)
        service = current_rdm_records.records_service
        draft = service.read_draft(g.identity, pid_value)._record
        service.require_permission(g.identity, "manage", record=draft)

        orcha = _orcha_client()
        feedback = resource_requestctx.data
        workflow_id = feedback["workflow_id"]

        token = _workflow_token(orcha, workflow_id)

        feedback_payload = {
            "field_path": feedback["field_path"],
            "rating": feedback["rating"],
            "comment": feedback["comment"],
            "user_id": str(g.identity.id),
        }

        try:
            response = requests.post(
                f"{orcha.base_url}/workflows/{quote(workflow_id, safe='')}/feedback",
                json=feedback_payload,
                headers=bearer_headers(token),
                timeout=10,
                verify=orcha.ssl_verify,
            )
            response.raise_for_status()
            return response.json(), 201
        except requests.Timeout:
            return {"error": "Feedback service timed out."}, 504
        except requests.ConnectionError:
            return {"error": "Feedback service unavailable."}, 503
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code in {401, 403}:
                return {"error": "Feedback service authorization failed."}, 502
            return {"error": "Failed to send feedback"}, 502
        except ValueError:
            return {"error": "Invalid response from feedback service."}, 502

    @require_orcha_enabled
    @request_view_args
    def orcha_proxy(self):
        """Proxy the subpath request to ORCHA."""
        subpath = resource_requestctx.view_args["subpath"]
        if not _PROXY_SUBPATH.fullmatch(subpath):
            abort(404)
        if authenticated_user not in g.identity.provides:
            abort(401)
        orcha = _orcha_client()
        upstream_url = f"{orcha.base_url}/{subpath}"
        params = request.args.to_dict(flat=False)
        upstream_headers = {}
        workflow_id = (
            subpath.removeprefix("workflows/")
            if subpath.startswith("workflows/")
            else ""
        )

        if workflow_id and "/" not in workflow_id:
            token = request.args.get("token")
            if token:
                upstream_headers["Authorization"] = f"Bearer {token}"
                params.pop("token", None)

        try:
            upstream = requests.get(
                upstream_url,
                params=params,
                headers=upstream_headers,
                stream=True,
                timeout=(10, 30),
                verify=orcha.ssl_verify,
            )
        except requests.Timeout:
            return jsonify({"error": "Workflow service timed out."}), 504
        except requests.ConnectionError:
            return jsonify({"error": "Workflow service unavailable."}), 503

        def generate():
            try:
                for chunk in upstream.iter_content(chunk_size=None):
                    if chunk:
                        yield chunk
            finally:
                upstream.close()

        headers = {
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        }
        response = Response(
            stream_with_context(generate()),
            status=upstream.status_code,
            headers=headers,
            mimetype=upstream.headers.get("Content-Type", "text/event-stream"),
        )
        response.call_on_close(upstream.close)
        return response


def create_blueprint(app):
    """Create the ORCHA blueprint."""
    return OrchaResource(OrchaResourceConfig()).as_blueprint()
