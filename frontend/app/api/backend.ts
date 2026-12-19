import { cookies, headers as requestHeaders } from "next/headers";

export async function fetchBackend(path: string, options: RequestInit) {
  const configured = process.env.PYTHON_API_URL;
  const base = new URL(configured ?? "http://127.0.0.1:8000");
  const headers = new Headers(options.headers);
  const clientId = process.env.CF_ACCESS_CLIENT_ID;
  const clientSecret = process.env.CF_ACCESS_CLIENT_SECRET;

  if (process.env.VERCEL && (!configured || base.protocol !== "https:" || !clientId || !clientSecret)) {
    throw new Error("Configure the protected backend before deploying ScholarBench.");
  }
  if (base.protocol === "https:" && clientId && clientSecret) {
    headers.set("CF-Access-Client-Id", clientId);
    headers.set("CF-Access-Client-Secret", clientSecret);
  }

  // Keep service credentials on the configured backend, including when it returns a redirect.
  base.pathname = `${base.pathname.replace(/\/$/, "")}/`;
  const jar = await cookies();
  const session = jar.get("scholar_session")?.value;
  if (session && /^[a-f0-9]{64}$/.test(session)) {
    headers.set("Cookie", `scholar_session=${session}`);
  }
  const response = await fetch(new URL(path.slice(1), base), { ...options, headers, redirect: "error" });
  const issued = response.headers.get("set-cookie")?.match(/^scholar_session=([a-f0-9]{64});/);
  if (issued) {
    jar.set("scholar_session", issued[1], {
      httpOnly: true, secure: Boolean(process.env.VERCEL) || (await requestHeaders()).get("x-forwarded-proto") === "https", sameSite: "lax", path: "/", maxAge: 30 * 86400,
    });
  }
  return response;
}
