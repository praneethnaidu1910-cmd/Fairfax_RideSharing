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

  socket.addEventListener("message", async (event) => {
    const match = JSON.parse(event.data);
    if (!match.request_ids.includes(myId)) {
      return; // belt-and-suspenders -- the server already filters this
    }

    const counterpartId = match.request_ids.find((id) => id !== myId);
    const counterpart = await fetchReveal(counterpartId);
    if (!counterpart) {
      waitingMessage.textContent =
        "You've been matched, but we couldn't load your ride partner's details -- reload this page to see them.";
      return;
    }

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
  });
})();
