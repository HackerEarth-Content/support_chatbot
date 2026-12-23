import { useEffect, useLayoutEffect, useRef, useState, type ClipboardEvent, type DragEvent, type KeyboardEvent } from "react";
import { CloseIcon, PaperclipIcon, SendIcon } from "@support/brand/icons";
import { errorCopy } from "../errors";
import { ACCEPTED, prepareScreenshot, type PreparedScreenshot } from "../screenshot";

export const MAX_CHARACTERS = 2000;
const COUNT_FROM = 1700;
const MAX_ROWS_HEIGHT = 168; // about six lines, then the field scrolls

type Props = {
  busy: boolean;
  disabled: boolean;
  onSend: (text: string, screenshot: PreparedScreenshot | null) => void;
  focusSignal: number;
  imageLimit: number | null; // set once this chat takes no more images
};

export function Composer({ busy, disabled, onSend, focusSignal, imageLimit }: Props) {
  const imagesFull = imageLimit !== null;
  const [text, setText] = useState("");
  const [shot, setShot] = useState<PreparedScreenshot | null>(null);
  const [preparing, setPreparing] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const field = useRef<HTMLTextAreaElement>(null);
  const picker = useRef<HTMLInputElement>(null);

  useLayoutEffect(() => {
    const element = field.current;
    if (!element) return;
    element.style.height = "auto";
    element.style.height = `${Math.min(element.scrollHeight, MAX_ROWS_HEIGHT)}px`;
  }, [text]);

  useEffect(() => field.current?.focus(), [focusSignal]);

  const attach = async (file: File | undefined) => {
    if (!file || imagesFull) return;
    setProblem(null);
    setPreparing(true);
    try {
      const prepared = await prepareScreenshot(file);
      setShot((previous) => {
        if (previous) URL.revokeObjectURL(previous.previewUrl);
        return prepared;
      });
    } catch (error) {
      setProblem(errorCopy(error));
    } finally {
      setPreparing(false);
    }
  };

  const removeShot = () => {
    if (shot) URL.revokeObjectURL(shot.previewUrl);
    setShot(null);
    field.current?.focus();
  };

  const trimmed = text.trim();
  const canSend = trimmed.length > 0 && trimmed.length <= MAX_CHARACTERS && !busy && !disabled && !preparing;

  const send = () => {
    if (!canSend) return;
    onSend(trimmed, shot); // the preview URL now belongs to the sent message
    setText("");
    setShot(null);
    setProblem(null);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      send();
    }
  };

  const onPaste = (event: ClipboardEvent<HTMLTextAreaElement>) => {
    const file = [...event.clipboardData.files].find((f) => ACCEPTED.includes(f.type));
    if (file) {
      event.preventDefault();
      void attach(file);
    }
  };

  const onDrop = (event: DragEvent<HTMLFormElement>) => {
    event.preventDefault();
    setDragging(false);
    void attach(event.dataTransfer.files[0]);
  };

  return (
    <form
      className="composer"
      data-dragging={dragging}
      onSubmit={(event) => {
        event.preventDefault();
        send();
      }}
      onDragOver={(event) => {
        if (event.dataTransfer.types.includes("Files")) {
          event.preventDefault();
          setDragging(true);
        }
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={onDrop}
    >
      {(shot || preparing) && (
        <div className="composer-attachment">
          {shot ? (
            <>
              <img src={shot.previewUrl} alt="" />
              <span className="composer-attachment-name">{shot.name}</span>
              <button type="button" className="icon-btn" aria-label="Remove screenshot" onClick={removeShot}>
                <CloseIcon size={18} />
              </button>
            </>
          ) : (
            <span className="composer-attachment-name">Preparing screenshot</span>
          )}
        </div>
      )}
      <label htmlFor="composer-text" className="visually-hidden">
        Your question
      </label>
      <textarea
        id="composer-text"
        ref={field}
        rows={1}
        value={text}
        placeholder={disabled ? "Start a new conversation to keep chatting" : "Ask about a test or an event"}
        disabled={disabled}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={onKeyDown}
        onPaste={onPaste}
        aria-describedby="composer-hint"
        aria-invalid={trimmed.length > MAX_CHARACTERS}
      />
      <div className="composer-bar">
        <input
          ref={picker}
          type="file"
          accept={ACCEPTED.join(",")}
          hidden
          onChange={(event) => {
            void attach(event.target.files?.[0]);
            event.target.value = "";
          }}
        />
        <button
          type="button"
          className="icon-btn"
          aria-label="Attach a screenshot"
          title="Attach a screenshot (PNG, JPEG or WebP)"
          disabled={disabled || preparing || imagesFull}
          onClick={() => picker.current?.click()}
        >
          <PaperclipIcon />
        </button>
        {text.length >= COUNT_FROM && (
          <span className="composer-count" data-over={text.length > MAX_CHARACTERS} aria-live="polite">
            {text.length} / {MAX_CHARACTERS}
          </span>
        )}
        <button type="submit" className="btn-primary composer-send" disabled={!canSend} aria-label="Send message">
          <SendIcon />
        </button>
      </div>
      {imagesFull && (
        <p className="composer-note" role="status">
          You've shared {imageLimit} images in this chat.
        </p>
      )}
      {problem && (
        <p className="composer-problem" role="alert">
          {problem}
        </p>
      )}
      <p id="composer-hint" className="visually-hidden">
        Press Enter to send, Shift and Enter for a new line. You can paste or drop a screenshot.
      </p>
    </form>
  );
}
