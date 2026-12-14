// SPDX-FileCopyrightText: 2026 CERN.
// SPDX-License-Identifier: GPL-3.0-or-later

/**
 * FAQ/help entries surfaced as suggestions while filling in the support form.
 *
 * Each entry needs a `title` and `keywords`, plus at least one of:
 * - `url`: links out to an existing FAQ/help page via the title text.
 * - `answer`: a short inline answer shown directly in the suggestion.
 *   `url` may still be set alongside `answer`. Rendered as HTML
 *   (like `description` in SUPPORT_ISSUE_CATEGORIES).
 */
const faqEntries = [
  {
    title: "Remove your record",
    answer: `If your record is less than 30-days old, you can delete it yourself.

Otherwise, you can set the record's visibility to restricted and optionally add a "Note" to provide extra information.`,
    url: "https://help.zenodo.org/docs/deposit/manage-records/#delete",
    keywords: [
      "delete record",
      "delete published",
      "delete publication",
      "remove record",
      "remove published",
      "remove publication",
      "removal request",
      "removal record",
      "withdrawal",
      "deletion record",
    ],
  },
  {
    title: "Conditions to delete a Zenodo account",
    answer: `Before opening your ticket, please verify that your account has no records and that you are not the sole owner or manager of a community.
If you still own records or communities, search our documentation for information on how to delete them, if possible, or open a ticket under the category <strong>Transfer ownership</strong> instead.`,
    keywords: [
      "delete account",
      "account deletion",
      "remove account",
      "removal account",
    ],
  },
  {
    title: "Why can't I create a new version of my record?",
    url: "https://support.zenodo.org/help/en-gb/1/251",
    keywords: ["version disabled", "external DOI restrictions", "create new version"],
  },
  {
    title: "Can a deleted record be restored?",
    url: "https://support.zenodo.org/help/en-gb/1/254",
    keywords: [
      "restore deleted",
      "undo deletion",
      "owner-deleted",
      "accidentally deleted",
    ],
  },
  {
    title: "Modify your files",
    answer: `If your record is less than 30-days old, you can replace your files yourself.

Beyond the 30-days grace-period, file modification is only possible for clear cases of copyright infringement 
or exposure of personal data.`,
    url: "https://help.zenodo.org/docs/deposit/manage-files/#modify",
    keywords: [
      "delete file",
      "replace file",
      "remove file",
      "remove document",
      "wrong file",
      "replace existing",
      "replace PDF",
      "replace document",
      "file replacement",
      "PDF replacement",
      "file removal",
    ],
  },
  {
    title: "Learn how to manage your quota",
    url: "https://help.zenodo.org/docs/deposit/manage-quota/",
    keywords: [
      "quota storage",
      "increase storage",
      "manage quota",
      "increase quota",
      "more quota",
      "more storage",
    ],
  },
  {
    title: "What can I upload to Zenodo?",
    url: "https://support.zenodo.org/help/en-gb/2/255",
    keywords: ["publish Zenodo", "eligibility", "AI policy"],
  },
  {
    title: "Change the visibility of your record",
    url: "https://support.zenodo.org/help/en-gb/1-upload-deposit/217-can-i-restrict-the-visibility-of-my-record",
    keywords: [
      "hide record",
      "hide file",
      "restrict access",
      "restricted access",
      "restrict visibility",
      "public visibility",
      "open access",
      "closed access",
    ],
  },
  {
    title: "Why can't I find my record by its DOI?",
    answer: `To resolve a DOI, you can either enter the DOI into the search box on the DOI website (doi.org), 
or you can directly resolve it by constructing the following link: https://doi.org/10.5281/zenodo.XXXXX

You can also search for your DOI in Zenodo by prefixing it with "doi:", for example: "doi:10.5281/zenodo.XXXXX"

Searching for your DOI on Google does not work, as the only guaranteed place where it will be indexed is via doi.org.`,
    url: "https://support.zenodo.org/help/en-gb/18-general/216-what-is-a-doi",
    keywords: ["resolve DOI", "search DOI", "searchable DOI", "secret link"],
  },
  {
    title: "My new DOI does not resolve yet",
    url: "https://support.zenodo.org/help/en-gb/18/252",
    keywords: ["resolve DOI", "DOI not registered", "DataCite"],
  },
  {
    title: "Safelisting accounts",
    answer: `Records from unverified accounts may be ranked lower in Zenodo search results and may not be indexed
by external search engines. If you have an <strong>institutional email address</strong>, you can link it to your 
Zenodo account to verify your affiliation.

We do not verify accounts without an institutional email.

In that case, we recommend you seek traditional means of publicising your work such as via workshops, journals 
and conferences on the subject area in which you work in.`,
    url: "https://support.zenodo.org/help/en-gb/2/235",
    keywords: [
      "safelist",
      "safelisted",
      "whitelist",
      "whitelisted",
      "noindex",
      "nofollow",
      "verify account",
      "unverified account",
      "verify affiliation",
      "institutional email",
      "ranked lower",
      "not indexed",
      "search engine",
      "account verification",
      "indexing",
      "Zenodo search",
    ],
  },
  {
    title: "Why does my GitHub/GitLab release fail with an error?",
    url: "https://support.zenodo.org/help/en-gb/24/204",
    keywords: ["GitHub release", "GitLab release", "failed release", "release error"],
  },
  {
    title: "Why does my GitLab group's projects not show up?",
    url: "https://support.zenodo.org/help/en-gb/24/238",
    keywords: ["GitLab group", "group project", "listed projects"],
  },
  {
    title: "Why does my GitHub organisations repositories not show up?",
    url: "https://support.zenodo.org/help/en-gb/24/51",
    keywords: ["GitHub organisation", "organisation repository", "listed repositories"],
  },
  {
    title: "How do you handle duplicate content and DOIs?",
    url: "https://support.zenodo.org/help/en-gb/13/236",
    keywords: [
      "duplicate upload",
      "duplicate dataset",
      "duplicate record",
      "merge duplicate",
    ],
  },
  {
    title: "What is Zenodo's privacy policy?",
    answer: `Zenodo is hosted at CERN. As an Intergovernmental Organization, CERN is not subject to the GDPR. The processing of personal data at CERN is instead governed by CERN's Operational Circular 11 (OC11), which provides equivalent protections.

If you wish to exercise your rights regarding personal data, including requesting access to or portability of your data, please consult our Privacy Policy for information on the applicable procedures.

Requests that do not follow the documented procedure will not be processed.`,
    url: "https://support.zenodo.org/help/en-gb/32-data-privacy/12-is-zenodo-compliant-with-the-eu-gdpr-and-or-the-swiss-fadp",
    keywords: [
      "GDPR",
      "right deletion",
      "data privacy",
      "Swiss FADP",
      "OC11",
      "privacy policy",
    ],
  },
];

export default faqEntries;
