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

1. Configure `RDM_RELATED_REDIRECT_HOSTS` with exact trusted hostnames
   (for example `["repository.ruangkarya.id"]`). The default empty list disables redirects.
   Only approve sites you trust to handle redirects safely.
2. Deploy the updated application and initialize the search mapping with
   `invenio rdm-records custom-fields init -f zenodo:redirect_url`.
3. In the upload or edit form, add a URL under **Related works**. Copy the
   same HTTPS URL into **Record redirect → Related work URL** and publish.
   Clear the redirect field and republish to disable it.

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
