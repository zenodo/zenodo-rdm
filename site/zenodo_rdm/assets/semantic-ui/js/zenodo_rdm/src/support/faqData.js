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
      "take down",
      "withdrawal",
      "deletion record",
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
    title: "Can I publish my research in Zenodo?",
    url: "https://support.zenodo.org/help/en-gb/2-content/141-what-content-is-not-suitable-for-zenodo",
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
    title: "Safelisting accounts",
    answer: `Records from unverified accounts may be ranked lower in Zenodo search results and may not be indexed
by external search engines. If you have an <strong>institutional email address</strong>, you can link it to your 
Zenodo account to verify your affiliation.

We do not verify accounts without an institutional email.

In that case, we recommend you seek traditional means of publicising your work such as via workshops, journals 
and conferences on the subject area in which you work in.`,
    url: "https://support.zenodo.org/help/en-gb/2-content/235-how-does-account-verification-affect-the-indexing-of-my-uploads",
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
];

export default faqEntries;
