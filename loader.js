/* loader.js: the gem animation, only for slow loads.
   Loaded async, so it never holds the page up. If the page is still being
   parsed one second after navigation the gem covers it, then clears as soon as
   the content is ready (4s at most). Normal loads never see it. */
(function () {
  if (document.readyState !== 'loading') return;
  var DELAY = 1000, MAX = 4000;
  var overlay, anim;
  var wait = setTimeout(show, Math.max(0, DELAY - performance.now()));
  document.addEventListener('DOMContentLoaded', function () {
    clearTimeout(wait);
    hide();
  });

  function show() {
    overlay = document.createElement('div');
    overlay.setAttribute('aria-hidden', 'true');
    overlay.style.cssText = 'position:fixed;inset:0;z-index:9999;display:flex;align-items:center;' +
      'justify-content:center;transition:opacity .3s ease;background:' +
      getComputedStyle(document.documentElement).getPropertyValue('--loader-bg').trim();
    if (!overlay.style.background) overlay.style.background = '#262730';
    var gem = document.createElement('div');
    gem.style.cssText = 'width:min(140px,30vw);aspect-ratio:1';
    overlay.appendChild(gem);
    document.documentElement.appendChild(overlay);

    var s = document.createElement('script');
    s.src = 'https://cdnjs.cloudflare.com/ajax/libs/lottie-web/5.12.2/lottie.min.js';
    s.integrity = 'sha512-jEnuDt6jfecCjthQAJ+ed0MTVA++5ZKmlUcmDGBv2vUI/REn6FuIdixLNnQT+vKusE2hhTk2is3cFvv5wA+Sgg==';
    s.crossOrigin = 'anonymous';
    s.referrerPolicy = 'no-referrer';
    s.onload = function () {
      if (!overlay) return;
      anim = window.lottie.loadAnimation({ container: gem, renderer: 'svg', loop: true, autoplay: true, path: '/loading-gem.json' });
    };
    document.head.appendChild(s);
    setTimeout(hide, MAX - DELAY);
  }

  function hide() {
    if (!overlay) return;
    var o = overlay;
    overlay = null;
    o.style.opacity = '0';
    o.style.pointerEvents = 'none';
    setTimeout(function () { if (anim) anim.destroy(); o.remove(); }, 350);
  }
})();
