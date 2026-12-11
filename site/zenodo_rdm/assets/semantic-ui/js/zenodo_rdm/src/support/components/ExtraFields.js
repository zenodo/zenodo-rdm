// SPDX-FileCopyrightText: 2026 CERN.
// SPDX-License-Identifier: GPL-3.0-or-later

import { PropTypes } from "prop-types";
import { TextField } from "react-invenio-forms";

/**
 * Renders the category-specific fields declared in the selected category's
 * `extra_fields` (see SUPPORT_ISSUE_CATEGORIES in config.py).
 */
export default function ExtraFields({ fields, disabled }) {
  if (fields.length === 0) {
    return null;
  }

  return (
    <>
      {fields.map((field) => (
        <TextField
          key={field.key}
          label={field.label}
          fieldPath={`extraFields.${field.key}`}
          required={field.required}
          disabled={disabled}
          fluid={false}
          className="field flex"
        />
      ))}
    </>
  );
}

ExtraFields.propTypes = {
  fields: PropTypes.array,
  disabled: PropTypes.bool,
};

ExtraFields.defaultProps = {
  fields: [],
  disabled: false,
};
