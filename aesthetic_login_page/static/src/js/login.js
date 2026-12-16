/** @odoo-module **/

const initEnterpriseLogin = () => {
    const root = document.querySelector('[data-login-interactive="true"]');
    const branding = document.querySelector('.o_erp_login_branding');
    if (!root || !branding) {
        return;
    }

    const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const touchDevice = window.matchMedia('(hover: none), (pointer: coarse)').matches;
    const interactive = !reduceMotion && !touchDevice;

    document.querySelectorAll('[data-magnetic-text]').forEach((element) => {
        const text = element.textContent;
        element.textContent = '';
        [...text].forEach((letter) => {
            const span = document.createElement('span');
            span.className = 'o_erp_letter';
            span.textContent = letter === ' ' ? '\u00a0' : letter;
            element.appendChild(span);
        });
    });

    const remember = root.querySelector('.o_erp_remember_checkbox');
    const loginInput = root.querySelector('input[name="login"]');
    const rememberedLogin = window.localStorage.getItem('odoo_erp_login');
    if (rememberedLogin && loginInput) {
        loginInput.value = rememberedLogin;
        remember.checked = true;
    }
    root.addEventListener('submit', () => {
        if (remember?.checked && loginInput?.value) {
            window.localStorage.setItem('odoo_erp_login', loginInput.value);
        } else {
            window.localStorage.removeItem('odoo_erp_login');
        }
    });

    if (!interactive) {
        return;
    }

    const button = root.querySelector('[data-magnetic="true"]');
    const letters = [...document.querySelectorAll('.o_erp_letter')];
    let frame;
    let pointerX = 0;
    let pointerY = 0;

    const render = () => {
        frame = undefined;
        const x = pointerX / window.innerWidth - 0.5;
        const y = pointerY / window.innerHeight - 0.5;
        branding.style.setProperty('--pointer-x', `${pointerX}px`);
        branding.style.setProperty('--pointer-y', `${pointerY}px`);
        branding.style.setProperty('--parallax-x', `${x * 18}px`);
        branding.style.setProperty('--parallax-y', `${y * 18}px`);
        letters.forEach((letter) => {
            const box = letter.getBoundingClientRect();
            const distance = Math.hypot(pointerX - (box.left + box.width / 2), pointerY - (box.top + box.height / 2));
            const strength = Math.max(0, 1 - distance / 170);
            letter.style.transform = `translate(${x * strength * 9}px, ${y * strength * 9}px)`;
        });
        if (button) {
            const box = button.getBoundingClientRect();
            const distance = Math.hypot(pointerX - (box.left + box.width / 2), pointerY - (box.top + box.height / 2));
            const strength = Math.max(0, 1 - distance / 220);
            button.style.transform = `translate(${x * strength * 7}px, ${y * strength * 7}px)`;
        }
    };

    branding.addEventListener('pointermove', (event) => {
        pointerX = event.clientX;
        pointerY = event.clientY;
        if (!frame) {
            frame = window.requestAnimationFrame(render);
        }
    }, { passive: true });

    branding.addEventListener('pointerleave', () => {
        branding.style.setProperty('--pointer-x', '-1000px');
        branding.style.setProperty('--pointer-y', '-1000px');
        letters.forEach((letter) => { letter.style.transform = ''; });
        if (button) { button.style.transform = ''; }
    });

    if (button) {
        button.addEventListener('click', (event) => {
            const ripple = document.createElement('span');
            ripple.className = 'o_erp_ripple';
            const box = button.getBoundingClientRect();
            ripple.style.left = `${event.clientX - box.left}px`;
            ripple.style.top = `${event.clientY - box.top}px`;
            button.appendChild(ripple);
            ripple.addEventListener('animationend', () => ripple.remove(), { once: true });
        });
    }
};

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initEnterpriseLogin, { once: true });
} else {
    initEnterpriseLogin();
}
