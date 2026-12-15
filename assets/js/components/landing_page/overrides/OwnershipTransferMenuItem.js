// SPDX-FileCopyrightText: 2026 CERN
// SPDX-License-Identifier: GPL-3.0-or-later
import { useEffect, useState } from "react";
import { i18next } from "@translations/invenio_app_rdm/i18next";
import PropTypes from "prop-types";
import { Dropdown, Button } from "semantic-ui-react";
import { http, withCancel } from "react-invenio-forms";
import { OwnershipTransferModal } from "./OwnershipTransferModal";

/**
 * "Transfer ownership" item of the record "Manage" dropdown menu.
 *
 * Rendered as a real child of the dropdown menu via the
 * `InvenioAppRdm.RecordLandingPage.ManageMenu.items` overridable slot,
 * so it keeps the native Semantic UI dropdown behaviour (the dropdown
 * closes on click and the modal opens on top).
 *
 * The item stays hidden when the backend does not allow the current
 * user to create a transfer request (not the record owner, feature
 * disabled, or the record is not published).
 */
export const OwnershipTransferMenuItem = ({ record }) => {
  const [status, setStatus] = useState(null);
  const [modalOpen, setModalOpen] = useState(false);
  const apiUrl = `/api/records/${record.id}/ownership-transfer`;
  const isPublished = record.is_published;

  useEffect(() => {
    if (!isPublished) return undefined;
    const cancellable = withCancel(http.get(apiUrl));
    cancellable.promise
      .then((response) => setStatus(response.data))
      .catch((error) => {
        // 403/404: feature disabled or not the owner, keep the item hidden.
        if (error !== "UNMOUNTED" && error?.response?.status >= 500) {
          console.error(error);
        }
      });
    return () => cancellable.cancel();
  }, [apiUrl, isPublished]);

  if (!status) return null;

  return (
    <>
      {status.existing_request ? (
        <Dropdown.Item>
          <Button
            fluid
            as="a"
            href={status.existing_request}
            className="basic"
            aria-haspopup="dialog"
            icon="external alternate"
            labelPosition="left"
            content={i18next.t("View transfer request")}
          />
        </Dropdown.Item>
      ) : (
        <Dropdown.Item>
          <Button
            fluid
            type="button"
            className="basic"
            aria-haspopup="dialog"
            icon="exchange"
            labelPosition="left"
            content={i18next.t("Transfer ownership")}
            onClick={() => setModalOpen(true)}
          />
        </Dropdown.Item>
      )}
      <OwnershipTransferModal
        open={modalOpen}
        handleClose={() => setModalOpen(false)}
        apiUrl={apiUrl}
      />
    </>
  );
};

OwnershipTransferMenuItem.propTypes = {
  record: PropTypes.object.isRequired,
};
