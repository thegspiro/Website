// Finds the help page that answers what someone typed, for the search boxes on
// Help home and Fix a problem (help-tasks.js) and the one in the help bar
// (help-search.js). It looks through the list the help build writes
// (app/help_theme/library.py): tasks, problems, error codes and guides.
//
// People often do not know what a thing is called here. So besides the words
// themselves it understands:
// - an error code, alone or anywhere in a pasted message, however it is typed
//   ("LB-AUTH-002", "lb auth 2", "error 413");
// - a pasted message, by the words that are rare elsewhere;
// - everyday words for what the guides call something else ("truck", "kicked
//   out", "recruit");
// - misspellings.
// Everything runs in the browser. Nothing that is typed is sent anywhere.
"use strict";

window.LbFind = (() => {
  const SMALL_WORDS = new Set(
    `a about after all also am an and any are as at be because been but by can could did do does for from get gets got
    had has have having he her here his how i if in into is it its just me my now of on or our please she so some than that
    the their them then there these they this to too try trying up us want wants was we were what when where which who why
    will with would you your logbook help page screen app say says said saying tell tells keep keeps`.split(/\s+/),
  );
  // Words said about anything that goes wrong. They show that a problem is
  // meant, and say nothing about which one.
  const TROUBLE = new Set(
    "error errors problem problems issue issues fail fails failed failing failure cant wont doesnt isnt not cannot unable stuck wrong bug crash crashes crashed missing refused denied invalid nothing never".split(
      " ",
    ),
  );
  // Said as more than one word, or with a dash, and written here as one.
  const PHRASES = [
    [/\b(?:can ?not|cant|unable to|couldnt|could not|wont let me)\b/g, "cant"],
    [/\b(?:log|sign)(?:ged|ging|ned|ning)?[\s-]?(?:me |us )?(?:in|on)(?:to)?\b/g, "signin"],
    [/\b(?:kicked|logged|logs|signed|signs|booted|kicks|kicking|signing|logging)[\s-]?(?:me |us )?(?:out|off)\b/g, "signedout"],
    [/\b(?:white|blank|empty|black)[\s-](?:screen|page)\b/g, "blank page"],
    [/\bpass[\s-]?(?:word|code)s?\b/g, "password"],
    [/\be[\s-]mails?\b/g, "email"],
    [/\bcheck(?:ed|ing)?[\s-]in\b/g, "checkin"],
    [/\b(?:two|2)[\s-]?(?:factor|step)\b|\b2fa\b/g, "mfa"],
    [/\bsign(?:ed|ing)?[\s-]up\b/g, "signup"],
    [/\btime[\s-]off\b/g, "timeoff"],
    [/\bwi[\s-]fi\b/g, "wifi"],
    [/\bgr[ea]yed[\s-]out\b/g, "greyed disabled"],
    [/\bhome[\s-]screen\b/g, "install phone"],
    [/\bnot (?:showing|there|appearing|visible|listed)(?: up)?\b/g, "missing"],
    [/\b(?:disappeared|vanished|went away)\b/g, "missing"],
    [/\bspread[\s-]sheets?\b/g, "spreadsheet"],
    [/\bbar[\s-]codes?\b/g, "barcode"],
  ];
  // Any word of a line finds the others, a little below the word itself.
  const SAME = `signin login signon signin
signedout session expired inactivity logout timeout
password credentials
forgot forgotten lost reset
locked lockout attempts
mfa authenticator verification code
truck rig engine apparatus vehicle ambulance unit medic ladder tanker
swap trade switch exchange cover
timeoff vacation leave absence pto
class course training lesson
certification cert license credential certificate
hours time credit
shift duty tour schedule scheduling roster
gear stuff equipment inventory turnout ppe uniform item
email mail smtp message notification
notification alert push notify reminder
text sms
phone mobile iphone android ipad tablet
picture photo image logo
recruit applicant prospect candidate probationary
member user person people firefighter employee
position role rank permission access
permission denied forbidden unauthorized allowed
vote ballot election voting
money budget finance expense payment dues invoice
reimbursement refund
spreadsheet excel csv import
upload attach attachment file document
delete remove erase
missing disappear hidden show appear empty
greyed disabled unavailable button
slow timeout hang freeze loading performance
blank white loading chunk crash
offline internet connection network connect wifi
server backend container docker
database mysql db
update upgrade version
install setup
backup restore recovery
badge card id
tag nfc
barcode scan scanner qr
checkin attendance arrive
meeting minutes agenda
physical medical exam doctor screening
truckcheck checklist inspection check
report export download print pdf
donation donor fundraising grant
store order apparel shirt
website public site
broken broke repair maintenance damaged deficiency
calendar google outlook ical
quickbooks accounting export
station building facility
signup register rsvp
dark theme color
address url link domain hostname
certificate https ssl tls
quiz test exam
evaluation review`
    .split("\n")
    .map((line) => line.split(" "));

  // "swapping", "swaps" and "swap" all find each other.
  const stem = (word) => {
    if (word.length < 4 || /\d/.test(word)) return word;
    const cut = word.replace(/(ings?|ed|es|s|e)$/, "");
    const base = cut.length > 2 ? cut : word;
    return base.length > 3 ? base.replace(/([bdgmnprt])\1$/, "$1") : base;
  };
  const plain = (text) =>
    PHRASES.reduce(
      (said, [pattern, word]) => said.replace(pattern, word),
      text.toLowerCase().replace(/['’]/g, ""),
    );
  const wordsOf = (text) => plain(text).match(/[a-z0-9]+/g) || [];

  const alike = new Map();
  for (const line of SAME) {
    const stems = [...new Set(line.map(stem))];
    for (const word of stems) {
      const others = alike.get(word) || new Set();
      for (const other of stems) if (other !== word) others.add(other);
      alike.set(word, others);
    }
  }

  // How many letters have to be added, dropped, changed or swapped with the
  // next one to make the words the same; more than the limit is not counted.
  const distance = (a, b, limit) => {
    if (Math.abs(a.length - b.length) > limit) return limit + 1;
    let before = [];
    let last = Array.from({ length: b.length + 1 }, (_, n) => n);
    for (let i = 1; i <= a.length; i += 1) {
      const row = [i];
      for (let j = 1; j <= b.length; j += 1) {
        const change = a[i - 1] === b[j - 1] ? 0 : 1;
        row[j] = Math.min(last[j] + 1, row[j - 1] + 1, last[j - 1] + change);
        if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) {
          row[j] = Math.min(row[j], before[j - 2] + 1);
        }
      }
      if (Math.min(...row) > limit) return limit + 1;
      before = last;
      last = row;
    }
    return last[b.length];
  };

  const prepare = (entries) => {
    const seenIn = new Map(); // stem -> how many entries have it
    const spoken = new Map(); // stem -> a word it stands for
    const read = (text) =>
      wordsOf(text).map((word) => {
        const base = stem(word);
        if (!spoken.has(base)) spoken.set(base, word);
        return base;
      });
    const known = entries.map((entry) => {
      const title = read(entry.t);
      const quoted = new Set(read(entry.q || ""));
      const other = new Set(read(`${entry.a} ${entry.k}`));
      for (const word of new Set([...title, ...quoted, ...other])) seenIn.set(word, (seenIn.get(word) || 0) + 1);
      return {
        entry,
        title,
        quoted,
        other,
        code: entry.y === "code" ? entry.t.split(":")[0] : "",
        said: [entry.t, ...(entry.q || "").split(" | ")].map((text) => ` ${wordsOf(text).join(" ")} `),
      };
    });
    return { known, seenIn, spoken, words: [...seenIn.keys()], codes: known.filter((item) => item.code) };
  };

  const rarity = (index, word) => Math.log(1 + index.known.length / (index.seenIn.get(word) || 0.5));

  // What a typed word may mean: itself, words like it, or, if nothing has it,
  // the nearest spelling.
  const meanings = (index, word, corrected) => {
    const base = stem(word);
    // "authenticating" is close to "authenticator"; "fire" is not to "first".
    const start = base.length > 4 ? base : word;
    const begins = start.length > 2 && index.words.some((other) => other.startsWith(start));
    const found = [[base, 1, start]];
    let from = base;
    if (!index.seenIn.has(base) && !begins && !alike.has(base) && base.length > 3 && !/\d/.test(base)) {
      const limit = word.length > 7 ? 2 : 1;
      let best;
      for (const other of index.words) {
        const far = distance(base, other, limit);
        // The first letter is seldom the wrong one.
        const cost = far + (other[0] === base[0] ? 0 : 0.5);
        if (far <= limit && other.length > 2 && (!best || cost < best.cost || (cost === best.cost && index.seenIn.get(other) > index.seenIn.get(best.other)))) {
          best = { other, cost };
        }
      }
      if (best) {
        from = best.other;
        found.push([from, 0.9, ""]);
        corrected.push(index.spoken.get(from));
      }
    }
    for (const other of alike.get(from) || []) found.push([other, 0.55, ""]);
    return { known: index.seenIn.has(base) || found.length > 1 || begins, found };
  };

  // ``start`` is the word as typed, which may not be finished yet.
  const points = (item, word, start) => {
    if (item.title.includes(word)) return 10;
    if (start.length > 2 && item.title.some((other) => other.startsWith(start))) return 7;
    if (item.quoted.has(word)) return 6;
    if (item.other.has(word)) return 3;
    return start.length > 2 && [...item.other].some((other) => other.startsWith(start)) ? 1 : 0;
  };

  // The codes meant by "LB-AUTH-002", "lb auth 2", "LB-AUTH" or "error 413".
  const findCodes = (index, text) => {
    const kinds = [...new Set(index.codes.map((item) => item.code.split("-")[1]))];
    if (!kinds.length) return null;
    const said = text.toUpperCase();
    const full = said.match(new RegExp(`(?:\\bLB[\\s_:–-]*)(${kinds.join("|")})(?:[\\s_:–-]*([0-9O]{1,3}))?(?![0-9A-Z])`));
    const bare = said.match(new RegExp(`\\b(${kinds.join("|")})[\\s_–-]?([0-9O]{3})(?![0-9A-Z])`));
    const match = full || bare;
    if (match) {
      const near = index.codes.filter((item) => item.code.startsWith(`LB-${match[1]}-`));
      if (!match[2]) return { name: "", exact: [], near };
      const number = match[2].replace(/O/g, "0");
      const name = `LB-${match[1]}-${number.padStart(3, "0")}`;
      const exact = near.filter((item) => item.code === name);
      // While it is being typed, "LB-AUTH-0" is the start of several.
      const begun = near.filter((item) => item.code.startsWith(`LB-${match[1]}-${number}`));
      return { name: exact.length ? "" : name, exact, near: exact.length || !begun.length ? near : begun };
    }
    const status = said.match(/^\s*([45]\d\d)\s*$|\b(?:ERROR|HTTP|STATUS|CODE)[\s:#]*(?:CODE[\s:#]*)?([45]\d\d)\b/);
    const name = status && `LB-API-${status[1] || status[2]}`;
    const exact = index.codes.filter((item) => item.code === name);
    return exact.length ? { name: "", exact, near: [] } : null;
  };

  const search = (index, query, limit = 8) => {
    const text = query.slice(0, 1000);
    const codes = findCodes(index, text);
    const corrected = [];
    const all = [...new Set(wordsOf(text))].slice(0, 60);
    const useful = all.filter((word) => !SMALL_WORDS.has(word) && !(codes && /^(lb|\d+)$/.test(word)));
    const about = useful.filter((word) => !TROUBLE.has(word));
    const words = about.length ? about : useful.length ? useful : codes ? [] : all;
    const trouble = useful.some((word) => TROUBLE.has(word));
    const asksHow = /^\s*how (?:do|can|to)\b/i.test(text);

    const terms = [];
    for (const word of words) {
      const { known, found } = meanings(index, word, corrected);
      // A name, or a number from someone's own message, says nothing here.
      if (known) terms.push({ found, weight: Math.max(...found.map(([base]) => (index.seenIn.has(base) ? rarity(index, base) : 0)), 1) });
    }
    const total = terms.reduce((sum, term) => sum + term.weight, 0) || 1;
    const typed = ` ${wordsOf(text).join(" ")} `;

    const scored = index.known
      .map((item) => {
        let score = 0;
        let covered = 0;
        const hit = new Set();
        for (const { found, weight } of terms) {
          let best = 0;
          for (const [base, worth, start] of found) {
            const value = points(item, base, start) * worth;
            if (value > best) best = value;
            if (value >= 5) hit.add(base);
          }
          score += best * weight;
          if (best) covered += weight;
        }
        const coverage = covered / total;
        let rank = (score / total) * (0.3 + 0.7 * coverage);
        if (!rank) return { item, rank, coverage };
        // How much of the title was said: short, exact titles come first.
        const own = item.title.filter((word) => !SMALL_WORDS.has(index.spoken.get(word)));
        if (own.length) rank += (3 * own.filter((word) => hit.has(word)).length) / own.length;
        // The message itself, whole, or a good part of it.
        if (item.said.some((said) => said.trim().split(" ").length > 2 && typed.includes(said))) rank += 8;
        else if (typed.trim().includes(" ") && item.said.some((said) => said.includes(typed))) rank += 6;
        const kind = item.entry.y;
        if (item.entry.c) rank += 0.8;
        if (kind === "problem" && trouble) rank += 1.5;
        if (kind === "code" && !trouble) rank -= 1;
        if (!kind && asksHow) rank += 1;
        if (!kind && trouble) rank -= 0.7;
        if (kind === "guide") rank -= 1;
        return { item, rank, coverage };
      })
      .filter(({ rank }) => rank > 0)
      .sort((a, b) => b.rank - a.rank);

    const enough = terms.length > 6 ? 0.25 : 0.5;
    const top = scored.length ? scored[0].rank : 0;
    const strong = scored.filter(({ rank, coverage }) => coverage >= enough && rank >= top * 0.4 && rank >= 2);
    const close = strong.length ? strong : scored.filter(({ rank }) => rank >= 1).slice(0, 4);
    const found = close.map(({ item }) => item);
    const listed = codes ? [...codes.exact, ...(about.length > 1 && codes.exact.length ? found : []), ...codes.near.slice(0, codes.exact.length ? 4 : undefined), ...found] : found;
    return {
      found: [...new Set(listed)].slice(0, limit).map((item) => item.entry),
      // What the note above the results says.
      unknownCode: codes ? codes.name : "",
      corrected: codes ? [] : [...new Set(corrected)],
      close: !codes && !strong.length,
    };
  };

  let index;
  const load = (address) => {
    index ??= fetch(address)
      .then((response) => (response.ok ? response.json() : Promise.reject(new Error(response.status))))
      .then(prepare)
      .catch(() => {
        index = undefined; // Asked for again at the next word.
        return prepare([]);
      });
    return index;
  };

  const note = ({ found, unknownCode, corrected, close }) => {
    if (unknownCode) return `There is no page for ${unknownCode}. ${found.length ? "Codes like it:" : ""}`.trim();
    if (!found.length) return "Nothing matches that. Try fewer words, or search every guide.";
    if (corrected.length) return `Showing results for “${corrected.join(" ")}”`;
    return close ? "Nothing matches all of that. The closest:" : "";
  };

  const element = (name, className, text) => {
    const node = document.createElement(name);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  };

  const KINDS = { problem: "Problem", code: "Error code", guide: "Guide" };
  const about = (entry) => {
    if (entry.y === "code") return KINDS.code;
    if (entry.y) return [KINDS[entry.y], entry.a].filter(Boolean).join(", ");
    return `${entry.a}${entry.s ? `, ${entry.s} steps` : ""}`;
  };

  // The results as list items, with the note first if there is one.
  const items = (result, base) => {
    const rows = result.found.map((entry) => {
      const link = element("a");
      link.href = `${base.replace(/\/?$/, "/")}${entry.u}`;
      link.append(element("strong", "", entry.t), element("small", "", about(entry)));
      if (entry.v) link.append(element("span", "lb-find__video", "Video"));
      const item = element("li");
      item.append(link);
      return item;
    });
    const text = note(result);
    return text ? [element("li", "lb-find__note", text), ...rows] : rows;
  };

  return { element, items, load, note, prepare, search };
})();
