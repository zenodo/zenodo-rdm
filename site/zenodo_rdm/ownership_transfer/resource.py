# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Ownership transfer API resource."""

import marshmallow as ma
from flask import g
from flask_resources import (
    HTTPJSONException,
    JSONDeserializer,
    RequestBodyParser,
    Resource,
    ResourceConfig,
    create_error_handler,
    from_conf,
    request_body_parser,
    request_parser,
    resource_requestctx,
    response_handler,
    route,
)
from invenio_i18n import lazy_gettext as _
from invenio_pidstore.errors import PIDDoesNotExistError
from invenio_records_resources.errors import validation_error_to_list_errors
from invenio_records_resources.resources.errors import ErrorHandlersMixin

from . import service

MAX_RECEIVER_SEARCH_SIZE = 50


class OwnershipTransferRequestSchema(ma.Schema):
    """Body of a request that creates an ownership transfer request."""

    class Meta:
        """Reject unknown keys."""

        unknown = ma.RAISE

    receiver = ma.fields.String(required=True, validate=ma.validate.Length(min=1))


class ObjectBodyParser(RequestBodyParser):
    """Parse a JSON body that must be an object and load it with a schema.

    An empty body loads as an empty object, so a request without a body is
    validated like ``{}``. Any other value that isn't a JSON object, such as
    a list or a string, fails the schema with a validation error.
    """

    def __init__(self, schema):
        """Constructor."""
        super().__init__(JSONDeserializer())
        self.schema = schema

    def parse(self):
        """Deserialize the body and load it with the schema."""
        data = super().parse()
        return self.schema().load({} if data is None else data)


def _validation_message(error):
    """Return a readable message for a marshmallow validation error."""
    messages = error.messages
    if isinstance(messages, dict):
        parts = []
        for field_messages in messages.values():
            if isinstance(field_messages, (list, tuple)):
                parts.extend(str(message) for message in field_messages)
            else:
                parts.append(str(field_messages))
        return " ".join(parts)
    if isinstance(messages, (list, tuple)):
        return " ".join(str(message) for message in messages)
    return str(messages)


class OwnershipTransferResourceConfig(ResourceConfig):
    """Ownership transfer resource configuration."""

    blueprint_name = "zenodo_ownership_transfer"
    url_prefix = "/records"

    routes = {
        "item": "/<pid_value>/ownership-transfer",
        "users": "/<pid_value>/ownership-transfer/users",
    }

    request_view_args = {"pid_value": ma.fields.String()}
    request_extra_args = {
        "q": ma.fields.String(allow_none=True),
        "size": ma.fields.Integer(
            allow_none=True, validate=ma.validate.Range(min=1)
        ),
    }
    request_body_parsers = {
        "application/json": ObjectBodyParser(OwnershipTransferRequestSchema),
    }


request_view_args = request_parser(from_conf("request_view_args"), location="view_args")
request_extra_args = request_parser(from_conf("request_extra_args"), location="args")
request_body = request_body_parser(
    parsers=from_conf("request_body_parsers"),
    default_content_type=from_conf("default_content_type"),
)


class OwnershipTransferResource(ErrorHandlersMixin, Resource):
    """Ownership transfer API resource."""

    error_handlers = {
        **ErrorHandlersMixin.error_handlers,
        ma.ValidationError: create_error_handler(
            lambda e: HTTPJSONException(
                code=400,
                description=_validation_message(e),
                errors=validation_error_to_list_errors(e),
            )
        ),
        PIDDoesNotExistError: create_error_handler(
            HTTPJSONException(code=404, description=_("The record does not exist."))
        ),
    }

    def create_url_rules(self):
        """Create the URL rules for the ownership transfer resource."""
        routes = self.config.routes
        return [
            route("GET", routes["item"], self.read_status),
            route("POST", routes["item"], self.create_request),
            route("GET", routes["users"], self.search_users),
        ]

    @request_view_args
    @response_handler()
    def read_status(self):
        """Return the record's open transfer request, if any."""
        pid_value = resource_requestctx.view_args["pid_value"]
        return service.read_status(g.identity, pid_value), 200

    @request_view_args
    @request_body
    @response_handler()
    def create_request(self):
        """Create and submit an ownership transfer request."""
        pid_value = resource_requestctx.view_args["pid_value"]
        item = service.request_transfer(g.identity, pid_value, resource_requestctx.data)
        return item.to_dict(), 201

    @request_view_args
    @request_extra_args
    @response_handler()
    def search_users(self):
        """Search users that can receive the record."""
        pid_value = resource_requestctx.view_args["pid_value"]
        q = resource_requestctx.args.get("q")
        size = resource_requestctx.args.get("size") or 10
        return (
            service.search_users(
                g.identity,
                pid_value,
                q=q,
                size=min(size, MAX_RECEIVER_SEARCH_SIZE),
            ),
            200,
        )
