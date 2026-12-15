// SPDX-FileCopyrightText: 2026 CERN.
// SPDX-License-Identifier: GPL-3.0-or-later

import { PropTypes } from "prop-types";
import { useFormikContext } from "formik";
import { TextField } from "react-invenio-forms";

const EXTRA_FIELD_TYPE_HINTS = {
  record_link: "The value doesn't look like a valid URL, DOI, or record ID",
};

// Entries are comma/newline-separated
function invalidEntries(value, pattern) {
  if (!value) {
    return [];
  }
  const regex = new RegExp(`^(?:${pattern})$`, "i");
  return value
    .split(/[,\n]+/)
    .map((entry) => entry.trim())
    .filter((entry) => entry.length > 0 && !regex.test(entry));
}

// Mirrors the backend's field validation as a non-blocking hint: the
// backend still re-validates on submit.
function ExtraFieldWithHint({ field, disabled }) {
  const { values, touched } = useFormikContext();
  const value = values.extraFields?.[field.key] || "";
  const isTouched = Boolean(touched.extraFields?.[field.key]);

  const hintSubject = EXTRA_FIELD_TYPE_HINTS[field.type];
  const showHint =
    Boolean(field.pattern) &&
    Boolean(hintSubject) &&
    isTouched &&
    invalidEntries(value, field.pattern).length > 0;

  return (
    <TextField
      label={field.label}
      fieldPath={`extraFields.${field.key}`}
      required={field.required}
      disabled={disabled}
      className="field flex"
      error={showHint ? hintSubject : undefined}
    />
  );
}

ExtraFieldWithHint.propTypes = {
  field: PropTypes.shape({
    key: PropTypes.string.isRequired,
    label: PropTypes.string.isRequired,
    required: PropTypes.bool,
    type: PropTypes.string,
    pattern: PropTypes.string,
  }).isRequired,
  disabled: PropTypes.bool,
};

ExtraFieldWithHint.defaultProps = {
  disabled: false,
};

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
        <ExtraFieldWithHint key={field.key} field={field} disabled={disabled} />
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
