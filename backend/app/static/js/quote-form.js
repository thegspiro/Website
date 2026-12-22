// Ignores typed characters that a field can't use: anything but digits in the
// member count, letters in the phone number. Pasted and autofilled text is left
// alone, so nothing is changed behind the visitor's back; the server checks
// every value and explains what to fix. The form works without this script.
"use strict";

const ALLOWED = {
  member_count: /^[0-9]*$/,
  phone: /^[0-9+().\-\s]*$/, // Same characters as PHONE_RE in app/forms.py.
};

for (const [id, allowed] of Object.entries(ALLOWED)) {
  document.getElementById(id)?.addEventListener("beforeinput", (event) => {
    if (event.inputType === "insertText" && event.data && !allowed.test(event.data)) {
      event.preventDefault();
    }
  });
}
