<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://about.zenodo.org/static/img/logos/zenodo-white-border.svg">
    <source media="(prefers-color-scheme: light)" srcset="https://about.zenodo.org/static/img/logos/zenodo-black-border.svg">
    <img alt="Zenodo logo" src="https://about.zenodo.org/static/img/logos/zenodo-white-border.svg" width="500">
  </picture>
</div>

## Development quick start

### Prerequisites

- [`uv`](https://docs.astral.sh/uv/getting-started/installation/#standalone-installer)
- [Docker](https://docs.docker.com/get-docker/)
- [Node.js 24.x](https://nodejs.org/) and [`pnpm` 12.x](https://pnpm.io/installation)
- [`libvips-dev`](https://www.libvips.org/install.html)

### Setup

Run the following commands:

```bash
git clone https://github.com/zenodo/zenodo-rdm.git
cd zenodo-rdm
uv tool install invenio-cli
invenio-cli check-requirements --development
invenio-cli install
invenio-cli services setup
invenio-cli run
```

### Update dependencies

#### Python

1. Run `invenio-cli packages lock`
2. (Optional) Use [`changelog.py`](https://github.com/slint/changelog.py) to generate the commit message via `changelog-py --package-filter "^invenio" --show-major-bumps --since HEAD`
3. Commit the updated `uv.lock`

> [!TIP]
> To selectively update a specific package, you can use:
>
> ```bash
> uv lock --upgrade-package <package-name>
> ```

#### JavaScript

1. Run `invenio-cli assets lock`
2. Commit the updated `pnpm-lock.yaml` and `package.json`

## Tests

Tests can be run by activating the `uv` virtual env first:

```bash
cd zenodo-rdm
source .venv/bin/activate
(zenodo-rdm-app)$ ./run-tests.sh
```

## Optional redirect to a related work

This feature runs on the server hosting the record. It does not change
doi.org registration or records on other installations, including zenodo.org.
Keep the DOI pointed at the canonical record URL.

### For publishers

1. In the upload or edit form, add the HTTPS URL of the work on your
   repository under **Related works**.
2. Copy that exact URL into **Record redirect → Related work URL** and
   publish. The hostname in the URL sets the domain for this record.
   For example, the URL below selects `repository.ruangkarya.id`.
3. To change the domain, update both URLs and republish. To disable the
   redirect, clear the redirect field and republish.

Anyone with permission to edit and publish the record can select the
destination. No administrator approval or DNS verification is required.
The setting applies only to the record. It does not register an exclusive
domain or establish ownership. Use a fully qualified hostname in ASCII
or Punycode without credentials or a port.

For the REST API, merge this fragment into the normal draft payload for
`POST /api/records` or `PUT /api/records/{id}/draft`. Preserve the other
metadata and related works. Choose the relation that describes the work.
Publish with `POST /api/records/{id}/draft/actions/publish`.

```json
{
  "metadata": {
    "related_identifiers": [
      {
        "scheme": "url",
        "identifier": "https://repository.ruangkarya.id/book/antropologi-budaya-sebagai-ilmu-bantu-sejarah/",
        "relation_type": {"id": "isidenticalto"}
      }
    ]
  },
  "custom_fields": {
    "zenodo:redirect_url": "https://repository.ruangkarya.id/book/antropologi-budaya-sebagai-ilmu-bantu-sejarah/"
  }
}
```

A direct GET or HEAD of a public record returns HTTP 302 before file listing
and template rendering. Record lookup and permission checks still run.
Requests with query parameters keep the normal record view. Use
`/records/{id}?view=1` to inspect the landing page or read JSON via
`/api/records/{id}`. Redirects skip landing page view statistics.

### For operators

After deployment, initialize the search mapping with
`invenio rdm-records custom-fields init -f zenodo:redirect_url`.

The destination is supplied by the depositor. Matching a related work
does not prove that the site is trustworthy. A depositor could direct
visitors to a misleading site. The application does not resolve the host,
inspect its content, or check subsequent redirects.

Set `RDM_RELATED_REDIRECT_BLOCKED_DOMAINS` to a list of domains to block
them and their subdomains on both new and existing records. For example,
`["example.org"]` also blocks `books.example.org`. The list defaults to
empty. Local hostnames, IP literals, the configured site domain and
doi.org are excluded independently of this list.
