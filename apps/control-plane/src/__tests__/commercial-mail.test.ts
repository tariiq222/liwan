import net from "node:net";
import { englishWorkspaceName, renderMail } from "../commercial/mail-layout.js";
import { describe, expect, it } from "vitest";
import {
  MailError,
  SmtpMailAdapter,
  buildMimeMessage,
  dotStuff,
  encodeHeaderWord,
  isLocalCapture,
  mailAdapterFromEnv,
  redact,
} from "../commercial/mail-adapter.js";
import {
  buildInvitationUrl,
  createInvitationToken,
  hashToken,
  invitationExpiry,
  isInvitationExpired,
  invitationContent,
  verifyToken,
} from "../commercial/invitation-tokens.js";

describe("mime", () => {
  it("encodes Arabic subject as RFC 2047 base64 and builds multipart", () => {
    const subj = "دعوة للانضمام إلى شركة الاختبار الطويلة جدا لتتجاوز حد الكلمة المشفرة";
    const enc = encodeHeaderWord(subj);
    const words = enc.split("\r\n ");
    expect(words.length).toBeGreaterThan(1);
    for (const w of words) expect(w.length).toBeLessThanOrEqual(75);
    const decoded = words.map((w) => Buffer.from(/^=\?UTF-8\?B\?(.*)\?=$/.exec(w)![1], "base64").toString("utf8")).join("");
    expect(decoded).toBe(subj);
    expect(encodeHeaderWord("Plain")).toBe("Plain");
    const m = buildMimeMessage(
      { to: "a@x.test", subject: "دعوة", text: "نص", html: "<p>x</p>", message_id: "id1@liwan" },
      "LiwanOS <no-reply@liwan.test>",
      new Date("2026-01-02T03:04:05Z"),
      "B",
    );
    expect(m).toContain("Message-ID: <id1@liwan>\r\n");
    expect(m).toContain("MIME-Version: 1.0\r\n");
    expect(m).toContain('multipart/alternative; boundary="B"');
    expect(m).toContain("Date: Fri, 02 Jan 2026 03:04:05 +0000");
    expect(m).not.toMatch(/[^\r]\n/);
    expect(m.endsWith("--B--\r\n")).toBe(true);
  });
  it("rejects header injection", () => {
    expect(() => buildMimeMessage({ to: "a@x\r\nBcc: z", subject: "s", text: "t", message_id: "i" }, "f@x")).toThrow(MailError);
  });
  it("dot-stuffs and terminates", () => {
    expect(dotStuff("a\r\n.b\r\n..c\r\n")).toBe("a\r\n..b\r\n...c\r\n.\r\n");
    expect(dotStuff(".x")).toBe("..x\r\n.\r\n");
  });
  it("redacts urls and tokens", () => {
    expect(redact("fail https://a.test/invite/accept?token=abc123 now")).not.toContain("abc123");
    expect(redact("fail https://a.test/invite/accept#token=abc123 now")).not.toContain("abc123");
    expect(new MailError("x", "token=SECRET1").message).not.toContain("SECRET1");
  });
});

describe("tokens", () => {
  it("hashes and verifies", () => {
    const { token, token_hash } = createInvitationToken();
    expect(token).toMatch(/^[A-Za-z0-9_-]{43}$/);
    expect(token_hash).toBe(hashToken(token));
    expect(token_hash).toMatch(/^[0-9a-f]{64}$/);
    expect(verifyToken(token, token_hash)).toBe(true);
    expect(verifyToken(token + "x", token_hash)).toBe(false);
    expect(verifyToken(token, "short")).toBe(false);
    expect(createInvitationToken().token).not.toBe(token);
  });
  it("url allowlist", () => {
    expect(buildInvitationUrl("https://app.liwanos.com", "t k")).toBe("https://app.liwanos.com/invite/accept#token=t%20k");
    expect(buildInvitationUrl("http://localhost:3000", "t")).toContain("localhost:3000/invite/accept");
    expect(buildInvitationUrl("http://acme.test", "t")).toContain("acme.test");
    expect(() => buildInvitationUrl("http://evil.com", "t")).toThrow();
    expect(() => buildInvitationUrl("javascript:alert(1)", "t")).toThrow();
    expect(() => buildInvitationUrl("not a url", "t")).toThrow();
  });
  it("expiry", () => {
    const now = new Date("2026-01-01T00:00:00Z");
    const e = invitationExpiry(3600, now);
    expect(e.toISOString()).toBe("2026-01-01T01:00:00.000Z");
    expect(isInvitationExpired(e, now)).toBe(false);
    expect(isInvitationExpired(e, e)).toBe(true);
    expect(() => invitationExpiry(0)).toThrow();
  });
  it("template is bilingual and escapes", () => {
    const t = renderMail(invitationContent({ companyName: `<b>"Acme"</b>`, url: "https://a.test/x?a=1&b=2", origin: null, tenantHost: false }));
    expect(t.html).not.toContain("<b>");
    expect(t.html).toContain("&lt;b&gt;");
    expect(t.html).toContain("a=1&amp;b=2");
    expect(t.text.indexOf("دعوتك")).toBeLessThan(t.text.indexOf("invited"));
    expect(t.subject).toContain("Invitation");
  });

  it("names the workspace in English by its host label only for a tenant host", () => {
    const base = { companyName: "ويب فيو", url: "https://webvue.liwanos.com/x", origin: "https://webvue.liwanos.com" };
    expect(renderMail(invitationContent({ ...base, tenantHost: true })).text).toContain("administer webvue");
    expect(renderMail(invitationContent({ ...base, tenantHost: false })).text).toContain("administer ويب فيو");
    expect(englishWorkspaceName("Acme", "https://app.liwanos.com", false)).toBe("Acme");
  });

  it("shows the workspace card only when its origin is known", () => {
    const named = renderMail(invitationContent({ companyName: "Acme", url: "https://a.test/x", origin: "https://a.test", tenantHost: false }));
    expect(named.text).toContain("Acme\nhttps://a.test/");
    expect(named.html).toContain("فتح");
    const plain = renderMail(invitationContent({ companyName: "Acme", url: "https://a.test/x", origin: null, tenantHost: false }));
    expect(plain.html).not.toContain("فتح ←");
  });
});

describe("env factory", () => {
  it("fails closed when unconfigured", () => {
    expect(() => mailAdapterFromEnv({})).toThrow(/mail_not_configured/);
    expect(() => mailAdapterFromEnv({ LIWAN_MAIL_SMTP_HOST: "h" })).toThrow(/mail_not_configured/);
    expect(() => mailAdapterFromEnv({ LIWAN_MAIL_SMTP_HOST: "h", LIWAN_MAIL_SMTP_PORT: "25", LIWAN_MAIL_FROM: "f@x", LIWAN_MAIL_SMTP_USER: "u" })).toThrow(/mail_not_configured/);
  });
  it("builds adapters", () => {
    const a = mailAdapterFromEnv({ LIWAN_MAIL_SMTP_HOST: "127.0.0.1", LIWAN_MAIL_SMTP_PORT: "55425", LIWAN_MAIL_FROM: "n@x.test" });
    expect(a).toBeInstanceOf(SmtpMailAdapter);
    expect((a as any).cfg.requireTls).toBe(false);
    const b = mailAdapterFromEnv({ LIWAN_MAIL_SMTP_HOST: "smtp.example.com", LIWAN_MAIL_SMTP_PORT: "587", LIWAN_MAIL_FROM: "n@x.test" });
    expect((b as any).cfg.requireTls).toBe(true);
    const c = mailAdapterFromEnv({ LIWAN_MAIL_MODE: "disabled" });
    return expect(c.send({ to: "a@b", subject: "s", text: "t", message_id: "m" })).rejects.toThrow(/mail_disabled/);
  });
  it("isLocalCapture", () => {
    expect(isLocalCapture("mailpit")).toBe(true);
    expect(isLocalCapture("localhost")).toBe(true);
    expect(isLocalCapture("smtp.example.com")).toBe(false);
  });
});

it("bounds an SMTP connection which stops responding during STARTTLS", async () => {
  const sockets = new Set<net.Socket>();
  const server = net.createServer(socket => {
    sockets.add(socket);
    socket.on("close", () => sockets.delete(socket));
    socket.write("220 ready\r\n");
    socket.on("data", data => {
      if (data.toString().startsWith("EHLO")) socket.write("250-hello\r\n250 STARTTLS\r\n");
      if (data.toString().startsWith("STARTTLS")) socket.write("220 start tls\r\n");
    });
  });
  await new Promise<void>(resolve => server.listen(0, "127.0.0.1", resolve));
  try {
    const port = (server.address() as net.AddressInfo).port;
    const adapter = new SmtpMailAdapter({ host: "127.0.0.1", port, requireTls: true, from: "n@x.test", totalTimeoutMs: 100 });
    const send = adapter.send({ to: "a@x.test", subject: "Subject", text: "Text", message_id: "message" });
    await expect(Promise.race([send, new Promise(resolve => setTimeout(() => resolve("hung"), 500))]))
      .rejects.toMatchObject({ code: "mail_timeout" });
  } finally {
    for (const socket of sockets) socket.destroy();
    await new Promise<void>(resolve => server.close(() => resolve()));
  }
});

const SMTP = process.env.LIWAN_MAILPIT_SMTP_PORT;
const API = process.env.LIWAN_MAILPIT_API_PORT;
describe.skipIf(!SMTP || !API)("mailpit integration (local capture, not external delivery)", () => {
  it("delivers Arabic invitation", async () => {
    const adapter = mailAdapterFromEnv({
      LIWAN_MAIL_SMTP_HOST: "127.0.0.1",
      LIWAN_MAIL_SMTP_PORT: SMTP,
      LIWAN_MAIL_FROM: "ليوان <no-reply@liwan.test>".replace("ليوان", "LiwanOS"),
    });
    const { token } = createInvitationToken();
    const url = buildInvitationUrl("http://admin.liwan.test", token);
    const tpl = renderMail(invitationContent({ companyName: "شركة الاختبار", url, origin: null, tenantHost: false }));
    const to = `admin-${Date.now()}@acme.test`;
    const res = await adapter.send({ to, ...tpl, message_id: `inv-${Date.now()}@liwan.test` });
    expect(res.accepted).toBe(true);
    const base = `http://127.0.0.1:${API}/api/v1`;
    const list = (await (await fetch(`${base}/messages`)).json()) as any;
    const hit = list.messages.find((m: any) => m.To.some((t: any) => t.Address === to));
    expect(hit).toBeTruthy();
    const full = (await (await fetch(`${base}/message/${hit.ID}`)).json()) as any;
    expect(full.Subject).toBe(tpl.subject);
    expect(full.Subject).toContain("شركة الاختبار");
    expect(full.To[0].Address).toBe(to);
    expect(full.Text).toContain(url);
    expect(full.HTML).toContain(url.replace(/&/g, "&amp;"));
  });
});
