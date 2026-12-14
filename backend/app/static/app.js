// Minimal vanilla JS for the "post a ride request" form (TASKS.md #11).
// Two jobs, no framework, no build step:
//   1. Turn a typed place name into lat/lng via GET /geocode (TASKS.md #10)
//      and stash it in the matching hidden input, so the form still posts
//      plain origin_lat/origin_lng fields the server already understands.
//   2. Show only the one-off or recurring schedule fields that match the
//      selected radio button, since a request has exactly one schedule type.

async function geocodeField(input) {
  const target = input.dataset.geocodeTarget;
  const status = document.getElementById(target + "_place_status");
  const latField = document.getElementById(target + "_lat");
  const lngField = document.getElementById(target + "_lng");
  const place = input.value.trim();

  if (!place) {
    latField.value = "";
    lngField.value = "";
    delete input.dataset.resolvedFor;
    status.textContent = "";
    return;
  }

  status.textContent = "Looking up...";
  try {
    const response = await fetch("/geocode?q=" + encodeURIComponent(place));
    if (response.status === 404) {
      // A confirmed "no such place" from the server -- safe to clear
      // whatever lat/lng was there before, since it no longer applies.
      latField.value = "";
      lngField.value = "";
      delete input.dataset.resolvedFor;
      status.textContent = "Couldn't find that place -- try a more specific name.";
      return;
    }
    if (!response.ok) {
      // A transient server/network problem, not "not found" -- leave any
      // previously-resolved lat/lng alone rather than wiping it out from
      // under a field the rider already filled in successfully. Also
      // leave resolvedFor exactly as it was (the place that lat/lng
      // actually came from, not this one) -- see ensureGeocodeFieldsMatchTypedPlace()
      // below for why that's what makes a later submit retry this lookup
      // instead of trusting a pairing that was never actually confirmed.
      status.textContent = "Lookup failed -- check your connection and try again.";
      return;
    }
    const location = await response.json();
    latField.value = location.lat;
    lngField.value = location.lng;
    input.dataset.resolvedFor = place;
    status.textContent = "Resolved to " + location.lat.toFixed(4) + ", " + location.lng.toFixed(4);
  } catch (err) {
    status.textContent = "Lookup failed -- check your connection and try again.";
  }
}

// geocodeField() only ever runs on a field's `blur` event -- but blurring
// isn't actually guaranteed to happen before the form submits. Pressing
// Enter inside a still-focused text input submits the form directly,
// without firing blur on that input first, and even a normal blur (tabbing
// or clicking elsewhere) only *starts* the async /geocode fetch -- the
// native, synchronous form submission that follows a click or Enter
// doesn't wait for it to finish. Either way, whatever origin_lat/origin_lng
// happened to be sitting in the hidden fields already -- correct for
// whatever place was typed *before* this edit, not the one on screen now --
// gets submitted as-is, with no error and nothing telling the rider their
// pickup/destination doesn't match what they typed. Confirmed this was
// real, not theoretical, with a live headless-Chromium script against a
// running server (same tool the root README's own #12 verification used):
// resolved origin_place to "Fairfax" (lat/lng correctly set), edited it to
// "Reston" without blurring, then pressed Enter directly in that same
// field -- the form submitted immediately, landed on /mine/<id> (a real,
// successful POST /requests), and the row that actually got stored still
// held Fairfax's coordinates, not Reston's, with the rider never told any
// of that happened. For a real app whose whole point is coordinating
// physical pickups (SCOPE.md), silently posting the wrong location is a
// much worse failure than the 404/transient-failure cases geocodeField()
// already guards above.
//
// Fix: every resolved field remembers which exact place string its current
// lat/lng actually came from (input.dataset.resolvedFor, set on a
// successful lookup above, cleared whenever lat/lng themselves get
// cleared). The form's own submit handler below intercepts every attempt
// to submit -- a click, Enter, anything -- and for any geocode-tracked
// field whose current text doesn't match that remembered value (edited
// since the last resolution, or never resolved at all), awaits a fresh
// geocodeField() call before letting the submission through. The already-
// correctly-resolved, unedited case (the common path) matches immediately
// and costs nothing extra; everything else gets a real lookup instead of
// a stale or absent one.
// Returns whether every geocode-tracked field's lat/lng now actually
// matches its own currently-typed place -- geocodeField() swallows its own
// fetch failures (a transient non-404 error, or a thrown network error)
// internally so a stale lat/lng from *before* the edit survives on screen
// with just an updated status message, rather than throwing. That made this
// function itself always resolve cleanly even when a lookup it just ran
// never actually caught the field up -- and the caller below used to treat
// "the await finished" as "safe to submit," so a field whose fresh lookup
// failed got submitted anyway with the previous place's stale lat/lng under
// the new place's name: the exact bug this function exists to prevent,
// just reached through "the retry fails" instead of "no retry ever ran."
// Confirmed real, not theoretical, with a live headless-Chromium script:
// resolved origin_place to "Fairfax" (lat/lng correctly set), edited it to
// "Reston" without blurring, then pressed Enter directly in that field with
// the next /geocode lookup stubbed to a transient 503 -- the form still
// submitted (a real, successful POST /requests), and the stored row held
// Fairfax's coordinates under a request that reads "Reston" everywhere a
// human looks at it.
async function ensureGeocodeFieldsMatchTypedPlace(form) {
  let allResolved = true;
  for (const input of form.querySelectorAll("[data-geocode-target]")) {
    const place = input.value.trim();
    if (place && input.dataset.resolvedFor === place) {
      continue;
    }
    await geocodeField(input);
    if (!(place && input.dataset.resolvedFor === place)) {
      allResolved = false;
    }
  }
  return allResolved;
}

function updateScheduleFieldsVisibility() {
  const selected = document.querySelector('input[name="schedule_type"]:checked');
  const isRecurring = selected && selected.value === "recurring";
  document.getElementById("one_off_fields").style.display = isRecurring ? "none" : "block";
  document.getElementById("recurring_fields").style.display = isRecurring ? "block" : "none";
}

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-geocode-target]").forEach((input) => {
    input.addEventListener("blur", () => geocodeField(input));
  });

  document.querySelectorAll('input[name="schedule_type"]').forEach((radio) => {
    radio.addEventListener("change", updateScheduleFieldsVisibility);
  });
  updateScheduleFieldsVisibility();

  const form = document.querySelector("form");
  if (form) {
    const submitButton = form.querySelector('button[type="submit"]');
    form.addEventListener("submit", (event) => {
      // Intercept every submission attempt (not just the ones that happen
      // to follow a blur) so a stale/unconfirmed lat-lng pairing never
      // reaches the server -- see ensureGeocodeFieldsMatchTypedPlace()
      // above for the real reproduction this closes. form.submit() below
      // bypasses the "submit" event entirely (no re-entrant loop) and
      // skips native constraint validation, but that's already been run
      // by the browser to get here in the first place, so nothing new
      // slips past it.
      event.preventDefault();

      // ensureGeocodeFieldsMatchTypedPlace() is async, so there's a real
      // window -- however short the already-resolved case, however long a
      // fresh lookup it has to await -- between this "submit" event firing
      // and form.submit() actually navigating away. Nothing used to stop a
      // second "submit" event (a second click on the button, or Enter right
      // after clicking it -- both ordinary things to do when nothing
      // visibly happens while the lookup is in flight) from running this
      // whole handler again in that window, each half independently
      // resolving and then calling form.submit() for real. Confirmed this
      // was real, not theoretical, with a live headless-Chromium script
      // against a running server: two near-simultaneous clicks on "Post
      // request" (the stubbed /geocode response delayed, to widen the same
      // window a slow real network would) produced two separate, real
      // POST /requests calls for the same rider -- identical origin,
      // destination, contact, and departure window -- and because they were
      // identical, they silently matched *each other* a moment later: the
      // rider landed on "Matched! Your ride partner, double-submit-tester:"
      // -- their own duplicate, not a real match with anyone else, and both
      // copies of what was meant to be one request were now spent on that
      // instead of ever being pooled for one.
      if (form.dataset.submitting === "true") {
        return;
      }
      form.dataset.submitting = "true";
      if (submitButton) {
        submitButton.disabled = true;
      }
      ensureGeocodeFieldsMatchTypedPlace(form).then((allResolved) => {
        if (allResolved) {
          form.submit();
          return;
        }
        // A fresh lookup for an edited field just failed -- geocodeField()
        // already updated that field's own status text with why (not
        // found, or a transient failure to retry). Don't submit a pairing
        // that was never actually confirmed; let the rider fix/retry.
        form.dataset.submitting = "false";
        if (submitButton) {
          submitButton.disabled = false;
        }
      });
    });
  }
});
