import { useEffect, useState } from "react";
import { AlertIcon, CloseIcon } from "@support/brand/icons";
import type { Banner, ChatApi } from "../api";

const DISMISSED = "hes:dismissed-banners"; // until the tab closes
const REFRESH_MS = 2 * 60_000;

function readDismissed(): number[] {
  try {
    const ids = JSON.parse(sessionStorage.getItem(DISMISSED) ?? "[]");
    return Array.isArray(ids) ? ids : [];
  } catch {
    return [];
  }
}

/** Notices from the support team, above the chat. Loaded only while the panel is open: the frame
 * exists on every host page, and most visitors never open it. */
export function Banners({ api, open }: { api: ChatApi; open: boolean }) {
  const [banners, setBanners] = useState<Banner[]>([]);
  const [dismissed, setDismissed] = useState(readDismissed);

  useEffect(() => {
    if (!open) return;
    let live = true;
    const load = () =>
      api.banners().then(
        (rows) => live && setBanners(rows),
        () => {}, // the chat works without them; the next refresh tries again
      );
    void load();
    const timer = setInterval(() => void load(), REFRESH_MS);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [api, open]);

  const dismiss = (id: number) => {
    const ids = [...dismissed, id];
    sessionStorage.setItem(DISMISSED, JSON.stringify(ids));
    setDismissed(ids);
  };

  return (
    <div className="banners" role="status">
      {banners
        .filter((banner) => !dismissed.includes(banner.id))
        .map((banner) => (
          <div key={banner.id} className="banner">
            <AlertIcon size={18} />
            <p>{banner.body}</p>
            <button type="button" className="icon-btn" aria-label="Dismiss notice" onClick={() => dismiss(banner.id)}>
              <CloseIcon size={16} />
            </button>
          </div>
        ))}
    </div>
  );
}
