// SPDX-FileCopyrightText: 2026 CERN.
// SPDX-License-Identifier: GPL-3.0-or-later

import { PropTypes } from "prop-types";
import { useEffect, useMemo, useState } from "react";
import damerauLevenshtein from "damerau-levenshtein";
import _debounce from "lodash/debounce";
import { Message, MessageHeader, List } from "semantic-ui-react";

import faqEntries from "../faqData";

const MAX_SUGGESTIONS = 3;
const DEBOUNCE_MS = 300;
// Cap on how many of the query's meaningful words are considered
const MAX_QUERY_WORDS = 100;
// How many extra unmatched content words are allowed between the words
// in a keyword, e.g. "quota storage" needs its two words within
// 1 + WINDOW_SLACK positions of each other in the query, so some
// natural phrasing in between ("my quota for extra storage") still counts
const WINDOW_SLACK = 3;

// Filler words that shouldn't count as meaningful content
const STOPWORDS = new Set([
  "a",
  "an",
  "the",
  "to",
  "of",
  "for",
  "is",
  "are",
  "do",
  "does",
  "can",
  "could",
  "would",
  "should",
  "my",
  "your",
  "how",
  "i",
  "you",
  "we",
  "they",
  "in",
  "on",
  "at",
  "it",
  "this",
  "that",
  "so",
  "be",
  "please",
  "and",
  "or",
]);

function meaningfulWords(text) {
  return text
    .toLowerCase()
    .split(/\s+/)
    .map((word) => word.replace(/[^\p{L}\p{N}]/gu, ""))
    .filter((word) => word.length >= 2 && !STOPWORDS.has(word));
}

// Decide whether a query word is a plausible typo of a keyword word
function editDistance(a, b) {
  return damerauLevenshtein(a, b).steps;
}

// How many character edits count as a plausible typo, scaled by lenght
function maxEditsAllowed(word) {
  // short words require an exact match
  if (word.length <= 3) {
    return 0;
  }
  if (word.length <= 7) {
    return 1;
  }
  return 2;
}

// Lowest edit distance from `keywordWord` to any of the query's words
function bestDistanceForWord(keywordWord, queryWords) {
  const cap = maxEditsAllowed(keywordWord);
  let best = null;
  queryWords.forEach((queryWord) => {
    const distance = editDistance(keywordWord, queryWord);
    if (distance <= cap && (best === null || distance < best)) {
      best = distance;
    }
  });
  return best;
}

// Candidate query-word positions (with their edit distance) where `word`
// plausibly matches, within its typo budget.
function matchCandidates(word, queryWords) {
  const cap = maxEditsAllowed(word);
  const candidates = [];
  queryWords.forEach((queryWord, index) => {
    const distance = editDistance(word, queryWord);
    if (distance <= cap) {
      candidates.push({ index, distance });
    }
  });
  return candidates;
}

// Among `candidatesPerKeyword` (one candidate list per phrase keyword), find the
// cheapest way to assign each phrase word a distinct query-word index that
// falls within [windowStart, windowEnd]. Returns the lowest total edit
// distance, or null if some phrase word has no candidate in this window.
function bestAssignmentInWindow(candidatesPerKeyword, windowStart, windowEnd) {
  const windowCandidates = candidatesPerKeyword.map((candidates) =>
    candidates.filter((c) => c.index >= windowStart && c.index <= windowEnd)
  );
  if (windowCandidates.some((candidates) => candidates.length === 0)) {
    return null;
  }

  let best = null;
  const usedIndices = new Set();
  const tryAssign = (wordIndex, totalDistance) => {
    if (wordIndex === windowCandidates.length) {
      if (best === null || totalDistance < best) {
        best = totalDistance;
      }
      return;
    }
    windowCandidates[wordIndex].forEach((candidate) => {
      if (usedIndices.has(candidate.index)) {
        return;
      }
      usedIndices.add(candidate.index);
      tryAssign(wordIndex + 1, totalDistance + candidate.distance);
      usedIndices.delete(candidate.index);
    });
  };
  tryAssign(0, 0);
  return best;
}

// A multi-word phrase only counts as matched if every one of its words has a match
// in the query's words (typos ok), AND those matched words are close together.
// Returns the lowest total edit distance across all windows (for ranking), or null.
function kwPhraseScore(kwPhrase, queryWords) {
  const kwPhraseWords = meaningfulWords(kwPhrase);
  if (kwPhraseWords.length === 0) {
    return null;
  }
  if (kwPhraseWords.length === 1) {
    return bestDistanceForWord(kwPhraseWords[0], queryWords);
  }

  const candidatesPerKeyword = kwPhraseWords.map((keyword) =>
    matchCandidates(keyword, queryWords)
  );
  // whole phrase doesn't match, returns null
  if (candidatesPerKeyword.some((candidates) => candidates.length === 0)) {
    return null;
  }

  const windowSize = kwPhraseWords.length + WINDOW_SLACK;
  let bestTotal = null;
  for (let start = 0; start < queryWords.length; start++) {
    const end = Math.min(start + windowSize - 1, queryWords.length - 1);
    const score = bestAssignmentInWindow(candidatesPerKeyword, start, end);
    if (score !== null && (bestTotal === null || score < bestTotal)) {
      bestTotal = score;
    }
    if (end === queryWords.length - 1) {
      break;
    }
  }
  return bestTotal;
}

/**
 * Matches the support form's subject/description against a curated list
 * of FAQ/help pages (`../faqData`) and suggests the best few
 */
export default function FaqSuggestions({ query }) {
  const [debouncedQuery, setDebouncedQuery] = useState(query);

  const debouncedSetQuery = useMemo(
    () => _debounce(setDebouncedQuery, DEBOUNCE_MS),
    []
  );

  useEffect(() => {
    debouncedSetQuery(query);
    return () => debouncedSetQuery.cancel();
  }, [query, debouncedSetQuery]);

  const suggestions = useMemo(() => {
    const queryWords = meaningfulWords(debouncedQuery).slice(0, MAX_QUERY_WORDS);
    if (queryWords.length === 0) {
      return [];
    }

    const bestScoreByItem = new Map();
    faqEntries.forEach((entry) => {
      const kwPhrases = [...entry.keywords];
      let bestScore = null;
      kwPhrases.forEach((phrase) => {
        const score = kwPhraseScore(phrase, queryWords);
        if (score !== null && (bestScore === null || score < bestScore)) {
          bestScore = score;
        }
      });
      if (bestScore !== null) {
        bestScoreByItem.set(entry, bestScore);
      }
    });

    return [...bestScoreByItem.entries()]
      .sort((a, b) => a[1] - b[1])
      .slice(0, MAX_SUGGESTIONS)
      .map(([item]) => item);
  }, [debouncedQuery]);

  if (suggestions.length === 0) {
    return null;
  }

  return (
    <div className="label-padding rel-mb-1 rel-mt-1">
      <Message info className="faq-suggestions">
        <MessageHeader>Check the following before opening a ticket</MessageHeader>
        <p>
          Please review the following documentation, as it might already answer your
          questions or help you resolve your request:
        </p>
        <List bulleted>
          {suggestions.map((suggestion) => (
            <List.Item key={suggestion.title}>
              {suggestion.url ? (
                <strong>
                  <a href={suggestion.url} target="_blank" rel="noopener noreferrer">
                    {suggestion.title}
                  </a>
                </strong>
              ) : (
                <strong>{suggestion.title}</strong>
              )}
              {suggestion.answer && (
                <>
                  {suggestion.answer.split("\n\n").map((paragraph) => (
                    <p
                      key={paragraph}
                      dangerouslySetInnerHTML={{ __html: paragraph }}
                    />
                  ))}
                </>
              )}
            </List.Item>
          ))}
        </List>
      </Message>
    </div>
  );
}

FaqSuggestions.propTypes = {
  query: PropTypes.string,
};

FaqSuggestions.defaultProps = {
  query: "",
};
