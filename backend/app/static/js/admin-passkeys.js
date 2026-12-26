// Passkeys in the admin area: the button on the sign-in page and the form on
// the Passkeys page. Both stay hidden where the browser has no passkeys, so
// password sign-in never depends on this script. The portal has its own copy
// of the browser calls in frontend/src/passkeys.ts.
"use strict";

const supported = Boolean(window.PublicKeyCredential && navigator.credentials);

function toBytes(text) {
  const base64 = text.replace(/-/g, "+").replace(/_/g, "/");
  return Uint8Array.from(atob(base64), (char) => char.charCodeAt(0));
}

function toText(buffer) {
  const binary = Array.from(new Uint8Array(buffer), (byte) => String.fromCharCode(byte)).join("");
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

async function askToSignIn(options) {
  const found = await navigator.credentials.get({
    publicKey: { ...options, challenge: toBytes(options.challenge), allowCredentials: [] },
  });
  const { clientDataJSON, authenticatorData, signature, userHandle } = found.response;
  return {
    id: found.id,
    rawId: toText(found.rawId),
    type: found.type,
    response: {
      clientDataJSON: toText(clientDataJSON),
      authenticatorData: toText(authenticatorData),
      signature: toText(signature),
      userHandle: userHandle ? toText(userHandle) : null,
    },
  };
}

async function askToCreate(options) {
  const made = await navigator.credentials.create({
    publicKey: {
      ...options,
      challenge: toBytes(options.challenge),
      user: { ...options.user, id: toBytes(options.user.id) },
      excludeCredentials: options.excludeCredentials.map((c) => ({ ...c, id: toBytes(c.id) })),
    },
  });
  return {
    id: made.id,
    rawId: toText(made.rawId),
    type: made.type,
    response: {
      clientDataJSON: toText(made.response.clientDataJSON),
      attestationObject: toText(made.response.attestationObject),
    },
  };
}

// An error whose message can be shown as it is.
class Problem extends Error {}

async function send(path, body) {
  let response;
  try {
    response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      credentials: "same-origin",
      body: JSON.stringify(body),
    });
  } catch {
    throw new Problem("Could not reach the server. Check your connection and try again.");
  }
  // Signed out meanwhile: the server sends every admin address to sign-in.
  if (response.redirected) throw new Problem("Sign in again to continue.");
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) {
    throw new Problem(typeof data?.detail === "string" ? data.detail : "Something went wrong. Try again.");
  }
  return data;
}

function explain(error) {
  if (error instanceof Problem) return error.message;
  if (error?.name === "InvalidStateError") return "This device already has a passkey for your account.";
  if (error?.name === "NotAllowedError") return "The passkey request was cancelled or timed out. Try again.";
  return "This browser could not use a passkey. Try again, or use your password.";
}

// Runs one attempt with the button off, and shows what went wrong, if anything.
async function attempt(button, notice, work) {
  button.disabled = true;
  notice.hidden = true;
  try {
    await work();
  } catch (error) {
    notice.textContent = explain(error);
    notice.hidden = false;
    button.disabled = false;
  }
}

const signIn = document.getElementById("passkey-sign-in");
if (signIn && supported) {
  const button = signIn.querySelector("button");
  const notice = signIn.querySelector('[role="alert"]');
  button.addEventListener("click", () =>
    attempt(button, notice, async () => {
      const { formToken, next } = signIn.dataset;
      const options = await send("/admin/passkey/options", { form_token: formToken });
      const credential = await askToSignIn(options);
      const answer = await send("/admin/passkey/sign-in", { form_token: formToken, next, credential });
      window.location.assign(answer.next);
    }),
  );
  signIn.hidden = false;
}

const add = document.getElementById("passkey-add");
if (add && supported) {
  const button = add.querySelector("button");
  const notice = add.querySelector('[role="alert"]');
  add.addEventListener("submit", (event) => {
    event.preventDefault();
    attempt(button, notice, async () => {
      const csrf_token = add.dataset.csrfToken;
      const { name, password } = Object.fromEntries(new FormData(add));
      const options = await send("/admin/passkeys/options", { csrf_token, password });
      const credential = await askToCreate(options);
      await send("/admin/passkeys", { csrf_token, name, credential });
      window.location.reload();
    });
  });
  add.hidden = false;
}
if (supported) document.getElementById("passkey-unsupported")?.remove();
