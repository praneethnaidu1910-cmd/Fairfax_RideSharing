// Live match updates for the "my request" page (TASKS.md #12). Opens a
// WebSocket to /matches and, the moment a MatchGroup mentioning this page's
// own request id arrives, fetches the counterpart's full reveal (task 7's
// viewer_request_id mechanism) and renders it -- no page reload.

(function () {
  const myId = window.MY_REQUEST_ID;
  if (!myId) {
    return;
  }

  const waitingMessage = document.getElementById("waiting-message");
  const revealBox = document.getElementById("reveal-box");

  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  const socket = new WebSocket(protocol + "//" + window.location.host + "/matches");

  socket.addEventListener("open", () => {
    // Tell the server which request this connection is actually watching
    // -- it only forwards a match that names this id (see
    // app/router.py's stream_matches() docstring: this used to be a
    // real, exploitable leak, not a defense-in-depth nicety -- every
    // connection used to receive every match's ids, no auth required).
    socket.send(JSON.stringify({ request_id: myId }));
  });

  // The MatchGroup event over the socket only ever means "go fetch the
  // reveal" -- it never carries the reveal itself. Before this fix, a
  // single failed fetch (a transient network hiccup, or a transient 5xx
  // from the server -- exactly the kind of thing geocodeField() in
  // app/static/app.js already treats as retry-worthy rather than fatal)
  // just `return`ed, leaving waitingMessage reading "Waiting for a
  // match... this page updates itself, no need to reload" forever, even
  // though the server-side match had already happened for real and would
  // never fire a second MatchGroup event for this same id to retry on.
  // Confirmed this was real, not theoretical, with a live headless-
  // Chromium script against a running server (same tool/technique as the
  // root README's own #12 verification): posted a rider, opened /mine/
  // <id>, stubbed the GET /requests/<counterpart>?viewer_request_id=
  // call this handler makes to return a transient 500, then posted a
  // real compatible rider from another connection -- the real match
  // landed (confirmed server-side: GET /requests/<id> came back
  // "matched"), but the page sat on "Waiting for a match..." the entire
  // time, with nothing on screen ever telling the rider a match had
  // actually happened. Retrying the same fetch a few times closes the
  // common transient case for free; if every attempt still fails (a
  // longer outage, not just a blip), telling the rider plainly -- instead
  // of silently doing nothing -- is what actually keeps this page's own
  // "no need to reload" promise honest, since reloading is exactly what
  // would have worked here (my_request_status() in app/web.py renders the
  // reveal server-side from the already-matched row).
  const REVEAL_FETCH_ATTEMPTS = 5;
  const REVEAL_FETCH_RETRY_DELAY_MS = 1000;

  async function fetchReveal(counterpartId) {
    const url = "/requests/" + counterpartId + "?viewer_request_id=" + myId;
    for (let attempt = 1; attempt <= REVEAL_FETCH_ATTEMPTS; attempt++) {
      try {
        const response = await fetch(url);
        if (response.ok) {
          return await response.json();
        }
      } catch (err) {
        // Network error -- treated the same as a non-ok response, fall
        // through to the retry below.
      }
      if (attempt < REVEAL_FETCH_ATTEMPTS) {
        await new Promise((resolve) => setTimeout(resolve, REVEAL_FETCH_RETRY_DELAY_MS));
      }
    }
    return null;
  }

  // Whether this page has already settled into a final, rendered state
  // (matched, cancelled, expired) -- checked by the status poll below so
  // it stops once there's nothing left to detect, and so it never
  // overwrites a real match render with a generic "reload" fallback if it
  // happens to fire in the same window as a genuine MatchGroup event.
  let settled = false;

  async function renderMatch(counterpartId) {
    const counterpart = await fetchReveal(counterpartId);
    if (!counterpart) {
      // Don't overwrite a message pollOwnStatus() already settled on
      // (e.g. its own "reload to see your ride partner's details"
      // fallback for this exact match, set while this fetch was still
      // retrying) with this strictly-less-useful "couldn't load" message.
      if (settled) {
        return;
      }
      waitingMessage.textContent =
        "You've been matched, but we couldn't load your ride partner's details -- reload this page to see them.";
      settled = true;
      return;
    }

    // A real, successfully-fetched reveal always wins, even if
    // pollOwnStatus() already settled this page on its own generic
    // "reload to see details" fallback in the meantime -- that fallback
    // only exists because *this* fetch hadn't resolved yet when the poll
    // last checked (STATUS_POLL_INTERVAL_MS can fire while fetchReveal()
    // is still mid-retry), and there's nothing else this data could be
    // wrongly clobbering: a genuine match is terminal (cancel_request()
    // only ever cancels an OPEN request), so the poll can never settle
    // this page on a *conflicting* status after a real match already
    // happened. Confirmed real, not theoretical, with a live script
    // before this fix: a reveal fetch that needed a few retries (a
    // transient failure, same shape task 65 already handles) sometimes
    // didn't resolve until just after the 5-second status poll had
    // already fired and settled this page on the generic fallback
    // message -- the real, by-then-successfully-fetched reveal was
    // silently discarded by the `if (settled) return` that used to sit
    // here, leaving the rider stuck being told to reload even though the
    // real data had already arrived and this page could have shown it
    // directly, the exact thing task 65's retry logic exists to avoid.
    waitingMessage.textContent = "Matched! Your ride partner, " + counterpart.rider_id + ":";
    revealBox.hidden = false;
    // Built with textContent, not innerHTML -- counterpart.contact/rider_id
    // are free text another rider typed into POST /requests with no
    // sanitization (SCOPE.md never restricts `contact` to a phone-number
    // shape), so interpolating them into an HTML string here would let a
    // malicious poster's contact field run as script in whoever they match
    // with's browser the moment the reveal renders.
    const list = document.createElement("ul");
    const addRevealItem = (label, value) => {
      const item = document.createElement("li");
      item.textContent = label + ": " + value;
      list.appendChild(item);
    };
    addRevealItem("Contact", counterpart.contact);
    addRevealItem("Pickup", counterpart.origin.lat + ", " + counterpart.origin.lng);
    addRevealItem("Dropoff", counterpart.destination.lat + ", " + counterpart.destination.lng);
    revealBox.replaceChildren(list);
    settled = true;
  }

  socket.addEventListener("message", async (event) => {
    const match = JSON.parse(event.data);
    if (!match.request_ids.includes(myId)) {
      return; // belt-and-suspenders -- the server already filters this
    }
    const counterpartId = match.request_ids.find((id) => id !== myId);
    await renderMatch(counterpartId);
  });

  // The socket above only ever carries a MatchGroup -- it has no way to
  // tell this page about a *cancellation* or an *expiry*, since neither
  // one is a match. Before this fix, cancelling this exact request (TASKS.md
  // #15) from anywhere other than this open tab -- another tab, another
  // device, a plain curl call, all perfectly ordinary given SCOPE.md's
  // open-join/no-login model -- left this page reading "Waiting for a
  // match... this page updates itself, no need to reload" forever, even
  // though the request had just become permanently unmatchable and a
  // plain reload of this exact URL would immediately show the real
  // "You cancelled this request" message (app/web.py's my_request_status()
  // already renders that correctly from a fresh load -- this page's own
  // *live* half just never learned about it). An expired one-off window
  // (TASKS.md #14) has the identical gap for the identical reason: it's
  // also a status change with no MatchGroup to carry it. Confirmed this
  // was real, not theoretical, with a live headless-Chromium script
  // against a running server: opened /mine/<id> with the request still
  // open, cancelled that same id from a separate connection, and the open
  // tab's own waiting-message element still read the original "no need to
  // reload" text three seconds later -- reloading the same URL correctly
  // showed the cancelled message immediately.
  //
  // Fix: poll this page's own status (GET /requests/{id}, the same
  // already-public, coarse endpoint GET /browse uses -- no new backend
  // route) every STATUS_POLL_INTERVAL_MS while still waiting, and update
  // the message the moment it's no longer "open". A "matched" status seen
  // here (rather than via the socket) has no counterpart id to fetch a
  // reveal with -- GET /requests/{id} deliberately never exposes
  // matched_with to anyone but the matched counterpart themselves
  // (app/router.py's get_request()) -- so that case falls back to asking
  // for a reload, the same honest fallback fetchReveal() already uses when
  // every retry of the real reveal fetch fails.
  const STATUS_POLL_INTERVAL_MS = 5000;

  async function pollOwnStatus() {
    while (!settled) {
      await new Promise((resolve) => setTimeout(resolve, STATUS_POLL_INTERVAL_MS));
      if (settled) {
        return;
      }
      let status;
      try {
        const response = await fetch("/requests/" + myId);
        if (!response.ok) {
          continue;
        }
        status = (await response.json()).status;
      } catch (err) {
        continue;
      }
      // renderMatch() (the websocket-driven path) can finish and settle
      // this page -- with a real, already-rendered reveal -- while this
      // exact fetch (started back when settled was still false) was still
      // in flight. Nothing between that `await fetch(...)` above and here
      // re-checked `settled` before this fix, so a "matched" status read
      // off a response that only landed *after* the real reveal already
      // rendered overwrote that correct "Matched! Your ride partner, X:"
      // message with this strictly-worse generic fallback regardless --
      // leaving the real reveal still visible in #reveal-box underneath
      // text that tells the rider to go reload for it. Confirmed real,
      // not theoretical, with a live headless-Chromium script against a
      // running server: delayed this exact fetch by 3s via route
      // interception so it was still in flight when a real, unstubbed
      // match rendered correctly first -- the delayed response landing
      // afterward still overwrote the correct message with the generic
      // one, with the real reveal left visibly contradicting it.
      // Bailing out here, after the fetch but before writing anything,
      // closes it the same way renderMatch()'s own unconditional write
      // already protects the opposite ordering (task 74).
      if (settled) {
        return;
      }
      if (status === "cancelled") {
        waitingMessage.textContent = "You cancelled this request -- it won't be matched.";
        settled = true;
      } else if (status === "expired") {
        waitingMessage.textContent = "This request's window has passed -- it won't be matched.";
        settled = true;
      } else if (status === "matched") {
        waitingMessage.textContent =
          "You've been matched -- reload this page to see your ride partner's details.";
        settled = true;
      }
    }
  }
  pollOwnStatus();
})();
