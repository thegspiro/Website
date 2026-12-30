import { useId, useRef, type ChangeEvent } from 'react';
import { FILE_TYPES, fileProblem, formatSize, MAX_FILES, type Attachment } from './api';

/** Files on a message, each a download link. */
export function AttachmentList({ files }: { files: Attachment[] | undefined }) {
  if (!files || files.length === 0) return null;
  return (
    <ul className="mt-3 space-y-1 border-t border-slate-200 pt-3 dark:border-slate-700" aria-label="Attached files">
      {files.map((file) => (
        <li key={file.id} className="flex flex-wrap items-center gap-2">
          <svg aria-hidden="true" viewBox="0 0 24 24" className="h-4 w-4 shrink-0 fill-none stroke-current stroke-2">
            <path d="M21 12.5 12.5 21a5.5 5.5 0 0 1-7.8-7.8l9-9a3.7 3.7 0 0 1 5.2 5.2l-9 9a1.8 1.8 0 0 1-2.6-2.6L15.5 7" />
          </svg>
          <a href={`/api/portal/attachments/${file.id}`} download={file.filename} className="min-w-0 wrap-anywhere">
            {file.filename}
          </a>
          <span className="hint">{formatSize(file.size)}</span>
        </li>
      ))}
    </ul>
  );
}

/**
 * Choose up to MAX_FILES files. Files that can't be sent are left out with
 * a reason, so the person knows before pressing Send.
 */
export function FilePicker({
  files,
  onChange,
  problems,
  onProblems,
}: {
  files: File[];
  onChange: (files: File[]) => void;
  problems: string[];
  onProblems: (problems: string[]) => void;
}) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);

  function add(event: ChangeEvent<HTMLInputElement>) {
    const chosen = Array.from(event.target.files ?? []);
    const next = [...files];
    const refused: string[] = [];
    for (const file of chosen) {
      const problem = fileProblem(file);
      if (problem) refused.push(`${file.name}: ${problem}.`);
      else if (next.length >= MAX_FILES) refused.push(`${file.name}: a message can have up to ${MAX_FILES} files.`);
      else next.push(file);
    }
    onChange(next);
    onProblems(refused);
    // Let the same file be chosen again after it is removed.
    if (input.current) input.current.value = '';
  }

  return (
    <div>
      <label className="label" htmlFor={id}>
        Attach files <span className="hint font-normal">(optional)</span>
      </label>
      <p className="hint mb-1" id={`${id}-hint`}>
        Up to {MAX_FILES} files, 10 MB each: screenshots, PDF, text or log files, CSV, Word or Excel.
      </p>
      <input
        ref={input}
        id={id}
        type="file"
        multiple
        accept={FILE_TYPES.join(',')}
        aria-describedby={`${id}-hint`}
        className="block max-w-full text-sm file:mr-3 file:cursor-pointer file:rounded-md file:border file:border-slate-400 file:bg-white file:px-3 file:py-1.5 file:font-semibold file:text-slate-900 dark:file:border-slate-500 dark:file:bg-slate-950 dark:file:text-slate-100"
        disabled={files.length >= MAX_FILES}
        onChange={add}
      />
      {problems.length > 0 && (
        <ul className="alert mt-2" role="alert">
          {problems.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
      )}
      {files.length > 0 && (
        <ul className="mt-2 space-y-1" aria-label="Files to send">
          {files.map((file, index) => (
            <li key={`${file.name}-${index}`} className="flex flex-wrap items-center gap-2">
              <span className="min-w-0 wrap-anywhere">{file.name}</span>
              <span className="hint">{formatSize(file.size)}</span>
              <button
                type="button"
                className="button-secondary px-2 py-0.5 text-sm"
                aria-label={`Remove ${file.name}`}
                onClick={() => onChange(files.filter((_, i) => i !== index))}
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
