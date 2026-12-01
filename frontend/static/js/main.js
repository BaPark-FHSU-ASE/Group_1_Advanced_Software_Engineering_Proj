// Stock Daddy — main.js
// Small touches that make the pages feel responsive. Everything here is an
// extra: every page still works with JavaScript turned off.

(function () {
    "use strict";

    // ── Toasts ────────────────────────────────────────────────────────────
    // Close each toast after its data-timeout. Hovering or tabbing into it
    // pauses the countdown so there's time to hit Undo.

    function closeToast(toast) {
        if (toast.classList.contains("is-leaving")) return;
        toast.classList.add("is-leaving");
        toast.addEventListener("animationend", function () { toast.remove(); }, { once: true });
        // Fallback in case animations are off
        setTimeout(function () { toast.remove(); }, 400);
    }

    function startToast(toast) {
        var total = parseInt(toast.dataset.timeout, 10) || 4500;
        var remaining = total;
        var startedAt = Date.now();
        var timer = null;

        toast.style.setProperty("--toast-duration", total + "ms");
        toast.classList.add("is-timed");

        function run() {
            startedAt = Date.now();
            timer = setTimeout(function () { closeToast(toast); }, remaining);
        }
        function pause() {
            if (timer === null) return;
            clearTimeout(timer);
            timer = null;
            remaining -= Date.now() - startedAt;
        }
        function resume() {
            if (timer === null && !toast.contains(document.activeElement)) run();
        }

        toast.addEventListener("mouseenter", pause);
        toast.addEventListener("mouseleave", resume);
        toast.addEventListener("focusin", pause);
        toast.addEventListener("focusout", function () { setTimeout(resume, 0); });

        var close = toast.querySelector(".toast-close");
        if (close) close.addEventListener("click", function () { closeToast(toast); });

        run();
    }

    document.querySelectorAll(".toast").forEach(startToast);

    // Escape closes the newest toast
    document.addEventListener("keydown", function (e) {
        if (e.key !== "Escape") return;
        var toasts = document.querySelectorAll(".toast:not(.is-leaving)");
        if (toasts.length) closeToast(toasts[toasts.length - 1]);
    });

    // ── Busy buttons ──────────────────────────────────────────────────────
    // When a form is sent, show a spinner on the button that sent it and stop
    // a second click from sending it twice (e.g. adding 10 items twice).
    // Search forms (GET) are left alone.

    document.addEventListener("submit", function (e) {
        var form = e.target;
        if ((form.method || "").toLowerCase() !== "post") return;
        if (form.dataset.sending === "1") { e.preventDefault(); return; }
        form.dataset.sending = "1";

        var button = e.submitter || form.querySelector("[type=submit]");
        if (!button) return;
        // Let the browser read the clicked button's name/value first
        setTimeout(function () {
            button.classList.add("is-busy");
            if (button.dataset.busyText) button.textContent = button.dataset.busyText;
        }, 0);
    });

    // Coming back with the browser's Back button can restore a page whose
    // buttons were left busy; reset them.
    window.addEventListener("pageshow", function (e) {
        if (!e.persisted) return;
        document.querySelectorAll("form[data-sending]").forEach(function (f) { delete f.dataset.sending; });
        document.querySelectorAll(".is-busy").forEach(function (b) { b.classList.remove("is-busy"); });
    });
})();
