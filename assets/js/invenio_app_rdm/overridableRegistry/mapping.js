// SPDX-FileCopyrightText: 2023 CERN
// SPDX-License-Identifier: GPL-3.0-or-later
import { ManageMenuItems } from "@js/invenio_app_rdm/landing_page/ManageMenuItems";
import { RecordManagementContainer } from "../../components/landing_page/overrides/RecordManagementContainer";
import { OwnershipTransferMenuItem } from "../../components/landing_page/overrides/OwnershipTransferMenuItem";
import SubcommunityCreateForm from "../../components/community/overrides/SubcommunityCreateForm";
import FileModificationModalMessage from "../../components/community/overrides/FileModificationModalMessage";
import { CustomAffiliationsSuggestions } from "../../components/react_invenio_forms/CustomAffiliationsSuggestions";
import { OrchaWaitlistBanner } from "../../components/deposit/overrides/OrchaWaitlistBanner";

/**
 * Zenodo's items for the record "Manage" dropdown menu, rendered before
 * the default upstream items (record deletion, admin actions).
 */
const ManageMenuItemsZenodo = (props) => (
  <>
    <OwnershipTransferMenuItem {...props} />
    <ManageMenuItems {...props} />
  </>
);

export const overriddenComponents = {
  "InvenioAppRdm.RecordLandingPage.ManageMenu.items": ManageMenuItemsZenodo,
  "InvenioAppRdm.RecordLandingPage.RecordManagement.container":
    RecordManagementContainer,
  "ReactInvenioForms.AffiliationsSuggestions.content":
    CustomAffiliationsSuggestions,
  "InvenioCommunities.CommunityCreateForm.layout": SubcommunityCreateForm,
  "InvenioAppRdm.Deposit.ModificationModal.message":
    FileModificationModalMessage,
  "InvenioAppRdm.Deposit.Files.before.container": OrchaWaitlistBanner,
};
