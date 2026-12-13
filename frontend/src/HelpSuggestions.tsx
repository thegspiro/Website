import { useEffect, useState } from 'react';
import { api } from './api';

export interface Suggestion {
  url: string;
  title: string;
  snippet: string;
}

// The API reads at most this much of the draft.
export const MAX_SUGGESTION_TEXT = 2000;
// Wait this long after the last keystroke before asking.
export const SUGGEST_DELAY_MS = 700;
const MIN_TEXT = 4;

/**
 * Guides from /help that match what the contact is typing. Best effort: if
 * the API fails or finds nothing, nothing is shown and the form works as
 * before. Links open in a new tab so the draft is not lost.
 */
export function HelpSuggestions({ text }: { text: string }) {
  const [found, setFound] = useState<Suggestion[]>([]);
  // By code point, like the API's limit, so an emoji is never cut in half.
  const draft = Array.from(text.trim()).slice(0, MAX_SUGGESTION_TEXT).join('');
  const tooShort = draft.length < MIN_TEXT;
  const suggestions = tooShort ? [] : found;

  useEffect(() => {
    if (tooShort) return;
    let current = true;
    const timer = window.setTimeout(() => {
      api<{ suggestions: Suggestion[] }>('/help-suggestions', { method: 'POST', body: { text: draft } })
        .then((answer) => {
          if (current) setFound(answer.suggestions.filter((s) => s.url.startsWith('/help/')));
        })
        .catch(() => {
          if (current) setFound([]);
        });
    }, SUGGEST_DELAY_MS);
    return () => {
      current = false;
      window.clearTimeout(timer);
    };
  }, [draft, tooShort]);

  return (
    <div aria-live="polite">
      {suggestions.length > 0 && (
        <section aria-labelledby="help-suggestions-title">
          <h2 className="text-base font-semibold" id="help-suggestions-title">
            These guides might help
          </h2>
          <p className="hint mb-2">They open in a new tab, so you will not lose what you have typed.</p>
          <ul className="space-y-2">
            {suggestions.map((s) => (
              <li key={s.url}>
                <a href={s.url} target="_blank" rel="noopener noreferrer">
                  {s.title}
                </a>
                {s.snippet && <p className="hint">{s.snippet}</p>}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
