-- SPDX-FileCopyrightText: 2026 CERN
-- SPDX-License-Identifier: GPL-3.0-or-later
-- Run once on existing PostgreSQL installations before deploying profile pictures.
-- Fresh installations create this table through invenio db create.
CREATE TABLE IF NOT EXISTS zenodo_profile_picture (
    user_id INTEGER PRIMARY KEY REFERENCES accounts_user(id) ON DELETE CASCADE,
    data BYTEA NOT NULL
);
