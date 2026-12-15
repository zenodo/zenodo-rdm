// SPDX-FileCopyrightText: 2026 CERN
// SPDX-License-Identifier: GPL-3.0-or-later
import { useRef, useState } from "react";
import { i18next } from "@translations/invenio_app_rdm/i18next";
import PropTypes from "prop-types";
import { ErrorMessage, http, withCancel } from "react-invenio-forms";
import {
  Button,
  Form,
  Message,
  Modal,
  ModalActions,
  ModalContent,
  ModalHeader,
} from "semantic-ui-react";
import { MembersSearchBar } from "@js/invenio_communities/members/invitations/invitationsModal/MemberSearchBar";

export const OwnershipTransferModal = ({ open, handleClose, apiUrl }) => {
  const [selected, setSelected] = useState({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(undefined);
  const lastSuggestions = useRef([]);
  const prevSelectedIds = useRef(new Set());

  const resetSelection = () => {
    setSelected({});
    prevSelectedIds.current = new Set();
  };

  const onClose = () => {
    if (loading) {
      // A submission is in flight: keep Cancel, Escape and the close icon
      // from dismissing the dialog, so its pending callback cannot act on
      // a dialog the owner believes to be closed (or a freshly reopened
      // one). The request is submitted either way.
      return;
    }
    resetSelection();
    setError(undefined);
    handleClose();
  };

  const fetchMembers = async (query) => {
    const response = await http.get(
      `${apiUrl}/users?q=${encodeURIComponent(query)}`
    );
    lastSuggestions.current = response.data?.hits?.hits || [];
    return response;
  };

  const handleChange = (members) => {
    // MembersSearchBar mutates `selectedMembers` in place, so copy to trigger
    // a re-render, and keep only the newly picked member: a record has a
    // single owner. The latest pick cannot be inferred from `Object.keys`,
    // because numeric-like keys iterate in ascending order ("10" before
    // "20") instead of insertion order — diff against the previous
    // selection instead.
    const currentIds = new Set(Object.keys(members));
    let addedId = null;
    currentIds.forEach((id) => {
      if (!prevSelectedIds.current.has(id)) {
        addedId = id;
      }
    });
    if (addedId === null) {
      // Nothing was added: a selection was removed. Keep a single remaining
      // member, otherwise clear the selection.
      const remaining = [...currentIds];
      addedId = remaining.length === 1 ? remaining[0] : null;
    }
    const nextSelected = addedId ? { [addedId]: members[addedId] } : {};
    prevSelectedIds.current = new Set(Object.keys(nextSelected));
    setSelected(nextSelected);
    setError(undefined);
  };

  const selectedIds = Object.keys(selected);
  const selectedUser =
    selectedIds.length === 1 ? selected[selectedIds[0]] : null;

  const selectedName = (() => {
    if (!selectedUser) return null;
    const raw = lastSuggestions.current.find(
      (u) => String(u.id) === String(selectedUser.id)
    );
    return raw?.username || selectedUser.name || selectedUser.id;
  })();

  const handleSubmit = async () => {
    if (!selectedUser) {
      setError(i18next.t("Please select a new owner."));
      return;
    }
    setLoading(true);
    setError(undefined);
    try {
      const response = await withCancel(
        http.post(apiUrl, { receiver: String(selectedUser.id) })
      ).promise;
      const url = response.data?.links?.self_html;
      if (url) {
        window.location.href = url;
      } else {
        window.location.reload();
      }
    } catch (e) {
      setError(
        e?.response?.data?.message ||
          e.message ||
          i18next.t("Unable to request ownership transfer.")
      );
      console.error(e);
      setLoading(false);
    }
  };

  return (
    <Modal
      open={open}
      closeIcon
      onClose={onClose}
      role="dialog"
      aria-modal="true"
      size="tiny"
      closeOnDimmerClick={false}
      closeOnEscape={!loading}
    >
      <ModalHeader>{i18next.t("Transfer ownership")}</ModalHeader>
      <ModalContent>
        <p>
          {i18next.t(
            "Transfer this record, including all its versions, to another user. The new owner needs to accept the request before the transfer takes effect."
          )}
        </p>
        <Form>
          <Form.Field>
            <label>{i18next.t("New owner")}</label>
            <MembersSearchBar
              existingEntities={[]}
              existingEntitiesDescription={i18next.t("Already selected")}
              fetchMembers={fetchMembers}
              selectedMembers={selected}
              handleChange={handleChange}
              searchType="user"
              placeholder={i18next.t("Search by full name or username")}
            />
            <label className="helptext rel-mt-1">
              {i18next.t(
                "Only users with a public profile who enabled “Allow ownership transfer requests” in their profile settings can be found."
              )}
            </label>
          </Form.Field>
        </Form>
        {selectedUser && (
          <Message info>
            {i18next.t("Ownership will be transferred to {{name}}.", {
              name: selectedName,
            })}
          </Message>
        )}
        {error && (
          <ErrorMessage
            header={i18next.t("Unable to request ownership transfer.")}
            content={error}
            icon="exclamation"
            className="text-align-left"
            negative
          />
        )}
      </ModalContent>
      <ModalActions>
        <Button
          type="button"
          onClick={onClose}
          content={i18next.t("Cancel")}
          floated="left"
          disabled={loading}
        />
        <Button
          type="button"
          className="primary"
          icon="exchange"
          content={i18next.t("Request transfer")}
          onClick={handleSubmit}
          loading={loading}
          disabled={loading || !selectedUser}
        />
      </ModalActions>
    </Modal>
  );
};

OwnershipTransferModal.propTypes = {
  open: PropTypes.bool.isRequired,
  handleClose: PropTypes.func.isRequired,
  apiUrl: PropTypes.string.isRequired,
};
