import {
  isPdfFile,
  registerSuggester,
  registerSuggestionBackend,
} from "../../suggestions/registry";
import { makeIcon } from "../../utils";

registerSuggestionBackend({
  trigger: (draftId) => `/uploads/${encodeURIComponent(draftId)}/orcha`,
  feedback: (draftId) => `/uploads/${encodeURIComponent(draftId)}/orcha/feedback`,
  acceptsFile: isPdfFile,
});

const getAffiliations = (creator) =>
  Array.isArray(creator?.affiliations)
    ? creator.affiliations.filter(Boolean)
    : [];

const creatorField = (creator) => ({
  person_or_org: {
    type: "personal",
    family_name: creator.name?.split(", ")[0] ?? creator.name ?? "",
    given_name: creator.name?.split(", ")[1] ?? "",
    identifiers: creator.orcid ? [{ identifier: creator.orcid, scheme: "orcid" }] : [],
  },
  affiliations: getAffiliations(creator).map((name) => ({ name })),
  role: "",
});

const renderAuthor = (author) => {
  const affiliations = getAffiliations(author);
  return (
    <>
      {author.orcid && <span>{makeIcon("orcid", author.orcid, author.name)} </span>}
      <strong> {author.name}</strong>
      {affiliations.length > 0 && <span> ({affiliations.join("; ")})</span>}
    </>
  );
};

const renderFundingEntry = (entry) => {
  const funderName = entry.funder?.name;
  const awardTitle = entry.award?.title;
  const awardNumber = entry.award?.number;
  if (funderName && !awardTitle && !awardNumber) {
    return <strong>{funderName}</strong>;
  }
  return (
    <>
      {awardTitle && (
        <strong>
          {awardTitle}
          {awardNumber && <span> ({awardNumber})</span>}
        </strong>
      )}
      {!awardTitle && awardNumber && <strong>{awardNumber}</strong>}
      {funderName && <div>{funderName}</div>}
    </>
  );
};

registerSuggester({
  field: "doi",
  fieldPath: "pids.doi",
  label: "DOI",
  serialize: (doi) => ({ identifier: doi, provider: "external" }),
  match: (doi, values) =>
    (values?.pids?.doi?.identifier ?? "").trim().toLowerCase() ===
    (doi ?? "").trim().toLowerCase(),
});

registerSuggester({ field: "title", label: "Title" });

registerSuggester({ field: "publication_date", label: "Publication date" });

registerSuggester({
  field: "creators",
  label: "Authors/Creators",
  apply: "append",
  serializeItem: creatorField,
  renderItem: renderAuthor,
  describeItem: (creator) => creator.name,
  match: (creators, values) => {
    const names = new Set(
      (values?.metadata?.creators ?? []).map((creator) =>
        [creator.person_or_org?.family_name, creator.person_or_org?.given_name]
          .filter(Boolean)
          .join(", ")
          .toLowerCase()
      )
    );
    return (
      Array.isArray(creators) && creators.every((c) => names.has(c.name?.toLowerCase()))
    );
  },
});

registerSuggester({
  field: "description",
  serialize: (value) => `<p>${value}</p>`,
  match: (value, values) =>
    (values?.metadata?.description ?? "").trim() === `<p>${(value ?? "").trim()}</p>`,
});

registerSuggester({
  field: "license",
  fieldPath: "metadata.rights",
  label: "License",
  apply: "append",
  describeItem: (license) => license.title || license.id,
  match: (licenses, values) =>
    Array.isArray(licenses) &&
    licenses.every((l) => (values?.metadata?.rights ?? []).some((r) => r.id === l.id)),
});

registerSuggester({ field: "copyright", label: "Copyright" });

registerSuggester({
  field: "funding",
  label: "Funding",
  apply: "append",
  renderItem: renderFundingEntry,
  describeItem: (entry) =>
    [entry.award?.title, entry.award?.number, entry.funder?.name]
      .filter(Boolean)
      .join(" "),
  match: (entries, values) =>
    Array.isArray(entries) &&
    entries.every((e) =>
      (values?.metadata?.funding ?? []).some(
        (f) => f.award?.id === e.award?.id && f.funder?.id === e.funder?.id
      )
    ),
});


const JOURNAL_PATH = "custom_fields.journal:journal";

[
  ["journal_name", "title", "Journal title"],
  ["journal_issn", "issn", "ISSN"],
  ["journal_volume", "volume", "Volume"],
  ["journal_issue", "issue", "Issue"],
  ["journal_pages", "pages", "Pages"],
].forEach(([field, key, label]) =>
  registerSuggester({ field, fieldPath: `${JOURNAL_PATH}.${key}`, label })
);
