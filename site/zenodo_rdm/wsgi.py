# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""WSGI middleware."""

import json

from werkzeug.wrappers import Response


class ChunkedRequestMiddleware:
    """Make the body of ``Transfer-Encoding: chunked`` requests readable.

    nginx decodes and buffers chunked bodies, and passes their size on as
    ``CONTENT_LENGTH``, but it also forwards the client's ``Transfer-Encoding`` header.
    Werkzeug then ignores the length and, for safety, reads an empty body. This breaks
    JSON requests, and makes file uploads silently store empty files.

    ``Transfer-Encoding`` only describes the connection between the client and the
    proxy, so it's dropped when the length is known. This relies on the app running
    behind a proxy that decodes chunked bodies.

    Without a length the body can't be read, so the request is rejected, unless the
    server marks the input as terminated, which Werkzeug supports.
    """

    def __init__(self, wsgi_app):
        """Constructor."""
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        """Handle a request."""
        transfer_encoding = environ.get("HTTP_TRANSFER_ENCODING", "")
        if "chunked" in transfer_encoding.lower():
            if environ.get("CONTENT_LENGTH"):
                del environ["HTTP_TRANSFER_ENCODING"]
            elif not environ.get("wsgi.input_terminated"):
                message = "Chunked requests without a known length are not supported."
                response = Response(
                    json.dumps({"status": 411, "message": message}),
                    status=411,
                    mimetype="application/json",
                )
                return response(environ, start_response)
        return self.wsgi_app(environ, start_response)


def register_chunked_requests(app):
    """Wrap the app to support chunked requests."""
    app.wsgi_app = ChunkedRequestMiddleware(app.wsgi_app)
