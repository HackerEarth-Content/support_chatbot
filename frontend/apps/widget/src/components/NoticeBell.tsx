import { useEffect, useRef, useState } from "react";
import { BellIcon } from "@support/brand/icons";
import type { Banner, ChatApi } from "../api";

const REFRESH_MS = 2 * 60_000;
const OPEN_MS = 15_000; // long enough to read a 200-character notice

/** Notices from the support team, behind a bell in the header. Loaded only while the panel is open:
 * the frame exists on every host page, and most visitors never open it. */
export function NoticeBell({ api, open }: { api: ChatApi; open: boolean }) {
  const [notices, setNotices] = useState<Banner[]>([]);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);

  useEffect(() => {
    if (!open) return;
    let live = true;
    const load = () =>
      api.banners().then(
        (rows) => live && setNotices(rows),
        () => {}, // the chat works without them; the next refresh tries again
      );
    void load();
    const refresh = setInterval(() => void load(), REFRESH_MS);
    return () => {
      live = false;
      clearInterval(refresh);
    };
  }, [api, open]);

  useEffect(() => () => clearTimeout(timer.current), []);

  if (notices.length === 0) return null;
  return (
    <>
      <button type="button" className="notice-bell" popoverTarget="notices" aria-label={`Notices: ${notices.length}`}>
        <BellIcon size={18} />
        {notices.length}
      </button>
      {/* The browser closes it on Escape or a click outside. */}
      <div
        id="notices"
        className="notice-list"
        popover="auto"
        onToggle={(event) => {
          const list = event.currentTarget;
          clearTimeout(timer.current);
          if (event.newState === "open") timer.current = setTimeout(() => list.hidePopover(), OPEN_MS);
        }}
      >
        {notices.map((notice) => (
          <p key={notice.id}>{notice.body}</p>
        ))}
      </div>
    </>
  );
}
