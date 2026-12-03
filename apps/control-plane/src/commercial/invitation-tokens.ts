import { createHash, randomBytes, timingSafeEqual } from "node:crypto";
import { englishWorkspaceName, type MailContent } from "./mail-layout.js";
import { workspaceCard } from "./return-origin.js";

/**
 * Invitation tokens. Only sha256(token) (hex) is persisted (column token_hash).
 * Single use: the DB layer must consume atomically, e.g.
 *   UPDATE invitations SET consumed_at = now()
 *   WHERE token_hash = $1 AND consumed_at IS NULL AND expires_at > now() RETURNING ...
 * Zero rows => invalid/used/expired. The raw token is never stored or logged.
 */
export function createInvitationToken(): { token: string; token_hash: string } {
  const token = randomBytes(32).toString("base64url");
  return { token, token_hash: hashToken(token) };
}

export function hashToken(token: string): string {
  return createHash("sha256").update(token, "utf8").digest("hex");
}

export function verifyToken(token: string, storedHash: string): boolean {
  const a = Buffer.from(hashToken(token), "utf8");
  const b = Buffer.from(String(storedHash), "utf8");
  if (a.length !== b.length) return false;
  return timingSafeEqual(a, b);
}

/** Caller supplies ttl seconds; no hidden default. */
export function invitationExpiry(ttlSeconds: number, now: Date = new Date()): Date {
  if (!Number.isFinite(ttlSeconds) || ttlSeconds <= 0) {
    throw new Error("invitation_ttl_invalid");
  }
  return new Date(now.getTime() + ttlSeconds * 1000);
}

export function isInvitationExpired(expiresAt: Date, now: Date = new Date()): boolean {
  return now.getTime() >= expiresAt.getTime();
}

export function isAllowedInvitationOrigin(origin: string): boolean {
  let u: URL;
  try {
    u = new URL(origin);
  } catch {
    return false;
  }
  if (u.username || u.password || u.hostname.includes("*")) return false;
  const host = u.hostname;
  if (u.protocol === "https:") return true;
  if (u.protocol === "http:") {
    return host === "localhost" || host === "127.0.0.1" || host.endsWith(".test") || host.endsWith(".localhost");
  }
  return false;
}

export function buildInvitationUrl(origin: string, token: string): string {
  if (!isAllowedInvitationOrigin(origin)) throw new Error("invitation_origin_not_allowed");
  const u = new URL(origin);
  return `${u.origin}/invite/accept#token=${encodeURIComponent(token)}`;
}

/** The invitation mail: the company, one button to the acceptance link, and the workspace address when it is known. */
export function invitationContent(input: { companyName: string; url: string; origin: string | null; tenantHost: boolean }): MailContent {
  const { companyName, url, origin } = input;
  const english = englishWorkspaceName(companyName, origin, input.tenantHost);
  return {
    title: { ar: `دعوة لإدارة ${companyName}`, en: `Invitation to administer ${english}` },
    tag: { ar: 'دعوة', en: 'Invitation' },
    blocks: [
      { type: "p", ar: `تمت دعوتك لإدارة ${companyName} على ليوان.`, en: `You have been invited to administer ${english} on LiwanOS.` },
      { type: "button", ar: "قبول الدعوة", en: "Accept the invitation", url },
      ...workspaceCard(companyName, origin),
      { type: "note", ar: "الرابط شخصي ويعمل مرة واحدة. إن لم تكن تتوقع هذه الدعوة فتجاهل الرسالة.", en: "The link is personal and works once. If you did not expect this invitation, ignore this email." },
    ],
  };
}
