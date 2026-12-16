/** @odoo-module **/

(() => {
    "use strict";

    const initErpLogin = () => {
        const shell = document.querySelector(".o_login:has(.o_erp_login_brand)");
        if (!shell || shell.dataset.erpReady === "1") return;
        shell.dataset.erpReady = "1";

        const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        const finePointer = window.matchMedia("(hover: hover) and (pointer: fine)").matches;
        if (reducedMotion) return;

        let frame = null;
        let pointerX = window.innerWidth / 2;
        let pointerY = window.innerHeight / 2;

        const updatePointer = (event) => {
            pointerX = event.clientX;
            pointerY = event.clientY;
            if (frame) return;
            frame = window.requestAnimationFrame(() => {
                const rect = shell.getBoundingClientRect();
                shell.style.setProperty("--erp-x", `${pointerX - rect.left}px`);
                shell.style.setProperty("--erp-y", `${pointerY - rect.top}px`);
                frame = null;
            });
        };

        if (finePointer) {
            shell.addEventListener("pointermove", updatePointer, { passive: true });

            shell.querySelectorAll("[data-magnetic]").forEach((element) => {
                element.addEventListener("pointermove", (event) => {
                    const rect = element.getBoundingClientRect();
                    const dx = (event.clientX - (rect.left + rect.width / 2)) * 0.10;
                    const dy = (event.clientY - (rect.top + rect.height / 2)) * 0.10;
                    element.style.transform = `translate3d(${dx}px, ${dy}px, 0)`;
                });
                element.addEventListener("pointerleave", () => {
                    element.style.transform = "";
                });
            });

            const panel = shell.querySelector(".oe_login_form");
            if (panel) {
                panel.addEventListener("pointermove", (event) => {
                    const rect = panel.getBoundingClientRect();
                    const x = (event.clientX - rect.left) / rect.width - 0.5;
                    const y = (event.clientY - rect.top) / rect.height - 0.5;
                    panel.style.transform = `perspective(900px) rotateX(${-y * 1.5}deg) rotateY(${x * 1.5}deg)`;
                });
                panel.addEventListener("pointerleave", () => {
                    panel.style.transform = "";
                });
            }
        }

        // Per-letter hover motion on the main heading. Text remains accessible to screen readers.
        const heading = shell.querySelector("[data-magnetic-text]");
        if (heading && finePointer) {
            const original = heading.textContent;
            heading.setAttribute("aria-label", original.trim().replace(/\s+/g, " "));
            heading.textContent = "";
            [...original].forEach((character) => {
                if (character === " " || character === "\n") {
                    heading.appendChild(document.createTextNode(character));
                    return;
                }
                const span = document.createElement("span");
                span.className = "o_erp_letter";
                span.textContent = character;
                span.setAttribute("aria-hidden", "true");
                span.addEventListener("pointerenter", () => span.classList.add("is-hovered"));
                span.addEventListener("pointerleave", () => span.classList.remove("is-hovered"));
                heading.appendChild(span);
            });
        }

        // Ripple feedback only; the native submit action is never intercepted.
        shell.querySelectorAll(".oe_login_form .btn-primary").forEach((button) => {
            button.addEventListener("pointerdown", (event) => {
                const rect = button.getBoundingClientRect();
                const ripple = document.createElement("span");
                ripple.className = "o_erp_ripple";
                ripple.style.left = `${event.clientX - rect.left}px`;
                ripple.style.top = `${event.clientY - rect.top}px`;
                button.appendChild(ripple);
                window.setTimeout(() => ripple.remove(), 650);
            });
        });
    };

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", initErpLogin, { once: true });
    } else {
        initErpLogin();
    }
})();
