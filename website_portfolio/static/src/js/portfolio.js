/** Website Portfolio — page interactions. */
(function () {
    'use strict';

    function ready(fn) {
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', fn, { once: true });
        } else {
            fn();
        }
    }

    ready(function () {
        var site = document.querySelector('.dp-site');
        if (!site) {
            return;
        }

        var reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        var isEditing = document.body.classList.contains('editor_enable');

        /* ---------------------------------------------------------------
           Scroll reveal — directional, staggered
           --------------------------------------------------------------- */
        var revealItems = Array.prototype.slice.call(site.querySelectorAll('.dp-reveal'));

        revealItems.forEach(function (el) {
            var parent = el.parentElement;
            if (!parent) {
                return;
            }
            var siblings = Array.prototype.filter.call(parent.children, function (child) {
                return child.classList.contains('dp-reveal');
            });
            var index = siblings.indexOf(el);
            if (index > 0 && !el.style.getPropertyValue('--dp-delay')) {
                el.style.setProperty('--dp-delay', Math.min(index * 70, 350) + 'ms');
            }
        });

        if (!reduceMotion && !isEditing && 'IntersectionObserver' in window) {
            var revealObserver = new IntersectionObserver(function (entries) {
                entries.forEach(function (entry) {
                    if (entry.isIntersecting) {
                        entry.target.classList.add('is-visible');
                        revealObserver.unobserve(entry.target);
                    }
                });
            }, { rootMargin: '0px 0px -8% 0px', threshold: 0.08 });

            revealItems.forEach(function (el) {
                var rect = el.getBoundingClientRect();
                el.classList.add('dp-reveal--hidden');
                if (rect.top < window.innerHeight * 0.92 && rect.bottom > 0) {
                    window.requestAnimationFrame(function () {
                        el.classList.add('is-visible');
                    });
                } else {
                    revealObserver.observe(el);
                }
            });
        }

        /* ---------------------------------------------------------------
           Animated counters
           --------------------------------------------------------------- */
        var counters = Array.prototype.slice.call(site.querySelectorAll('[data-dp-count]'));

        function runCounter(el) {
            var target = parseInt(el.getAttribute('data-dp-count'), 10);
            if (isNaN(target)) {
                return;
            }
            if (reduceMotion || document.hidden) {
                el.textContent = String(target);
                return;
            }
            var duration = 950;
            var start = null;
            function step(now) {
                if (start === null) {
                    start = now;
                }
                var progress = Math.min((now - start) / duration, 1);
                var eased = 1 - Math.pow(1 - progress, 3);
                el.textContent = String(Math.round(target * eased));
                if (progress < 1) {
                    window.requestAnimationFrame(step);
                }
            }
            window.requestAnimationFrame(step);
            window.setTimeout(function () {
                el.textContent = String(target);
            }, duration + 150);
        }

        if (counters.length) {
            if (reduceMotion || isEditing || !('IntersectionObserver' in window)) {
                counters.forEach(runCounter);
            } else {
                var counterObserver = new IntersectionObserver(function (entries) {
                    entries.forEach(function (entry) {
                        if (entry.isIntersecting) {
                            runCounter(entry.target);
                            counterObserver.unobserve(entry.target);
                        }
                    });
                }, { threshold: 0.6 });
                counters.forEach(function (el) {
                    counterObserver.observe(el);
                });
            }
        }

        /* ---------------------------------------------------------------
           Hero portrait parallax
           --------------------------------------------------------------- */
        var hero = site.querySelector('.dp-hero--photo');
        var heroMedia = site.querySelector('.dp-hero__portrait-inner img');
        var ticking = false;

        function updateParallax() {
            ticking = false;
            if (!hero || !heroMedia) {
                return;
            }
            var rect = hero.getBoundingClientRect();
            if (rect.bottom < 0) {
                return;
            }
            var scrolled = Math.max(0, -rect.top);
            var shift = Math.min(scrolled * 0.06, 34);
            heroMedia.style.transform = 'translate3d(0, ' + shift.toFixed(1) + 'px, 0) scale(1.12)';
        }

        function onScroll() {
            if (!ticking) {
                ticking = true;
                window.requestAnimationFrame(updateParallax);
            }
        }

        if (hero && heroMedia && !reduceMotion && !isEditing) {
            window.addEventListener('scroll', onScroll, { passive: true });
            updateParallax();
        }
    });
})();
