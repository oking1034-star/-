(() => {
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  let deferredPrompt = null;
  const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent) && !window.MSStream;
  const isStandalone =
    window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone === true;

  function setupButtons() {
    const btns = document.querySelectorAll("[data-pwa-install]");
    btns.forEach((btn) => {
      if (isStandalone) {
        btn.classList.add("hidden");
        return;
      }
      if (deferredPrompt || isIOS) {
        btn.classList.remove("hidden");
      }
      btn.addEventListener("click", async () => {
        if (deferredPrompt) {
          deferredPrompt.prompt();
          try {
            await deferredPrompt.userChoice;
          } catch (_) {}
          deferredPrompt = null;
          btn.classList.add("hidden");
        } else if (isIOS) {
          alert("لتثبيت اللعبة على الآيفون:\n1. اضغط زر المشاركة (⬆️) أسفل المتصفح\n2. اختر «إضافة إلى الصفحة الرئيسية» (Add to Home Screen)");
        }
      });
    });
  }

  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferredPrompt = e;
    setupButtons();
  });

  document.addEventListener("DOMContentLoaded", setupButtons);
})();
