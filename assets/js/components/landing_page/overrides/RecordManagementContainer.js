// SPDX-FileCopyrightText: 2023-2026 CERN
// SPDX-License-Identifier: GPL-3.0-or-later
import PropTypes from "prop-types";
import { UpgradeLegacyRecordButton } from "./UpgradeLegacyRecordButton";

/**
 * Zenodo additions to the record management sidebar.
 *
 * The `RecordManagement.container` slot takes a single component, so all
 * Zenodo sidebar buttons are rendered from here. Items of the "Manage"
 * dropdown menu are instead added via the
 * `InvenioAppRdm.RecordLandingPage.ManageMenu.items` overridable slot.
 */
export const RecordManagementContainer = (props) => {
  const { record, currentUserId, isPreviewSubmissionRequest } = props;
  return (
    <UpgradeLegacyRecordButton
      record={record}
      currentUserId={currentUserId}
      isPreviewSubmissionRequest={isPreviewSubmissionRequest}
    />
  );
};

RecordManagementContainer.propTypes = {
  record: PropTypes.object.isRequired,
  currentUserId: PropTypes.string.isRequired,
  isPreviewSubmissionRequest: PropTypes.bool.isRequired,
};
