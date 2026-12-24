/** Stricter than the browser's own check, which accepts "name@domain". */
const FORMAT = /^[^\s@]+@[^\s@]+\.[A-Za-z]{2,}$/;

/** Misspellings of large providers. Several accept mail, so a DNS check lets them through. */
const TYPOS: Record<string, string> = {
  "gmial.com": "gmail.com", "gmai.com": "gmail.com", "gmal.com": "gmail.com", "gamil.com": "gmail.com",
  "gnail.com": "gmail.com", "gmaill.com": "gmail.com", "gmail.co": "gmail.com", "gmail.cm": "gmail.com",
  "yaho.com": "yahoo.com", "yahooo.com": "yahoo.com", "hotmal.com": "hotmail.com", "hotmial.com": "hotmail.com",
  "outlok.com": "outlook.com",
};

/** What is wrong with the address as typed, or null if nothing is. */
export function emailProblem(address: string): string | null {
  if (!FORMAT.test(address)) return "Enter a full email address, like name@example.com.";
  const [name, domain] = address.toLowerCase().split("@") as [string, string];
  const meant = TYPOS[domain] ?? (domain.endsWith(".con") ? `${domain.slice(0, -4)}.com` : null);
  if (meant) return `Did you mean ${address.split("@")[0]}@${meant}?`;
  if (domain === "gmail.com" || domain === "googlemail.com") {
    // Gmail's own rules: letters, numbers and single dots, 6 to 30 without the dots; "+tag" is free.
    const user = name.split("+")[0]!;
    const length = user.replaceAll(".", "").length;
    if (!/^[a-z0-9]+(\.[a-z0-9]+)*$/.test(user) || length < 6 || length > 30)
      return "That isn't a valid Gmail address. Check the part before @.";
  }
  return null;
}
