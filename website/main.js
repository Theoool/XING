(() => {
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const header = document.querySelector('[data-header]');
  const navToggle = document.querySelector('.nav-toggle');
  const mobileMenu = document.getElementById('mobile-menu');
  const mobileBreakpoint = 820;

  function updateHeader() {
    if (!header) return;
    header.classList.toggle('is-scrolled', window.scrollY > 20);
  }

  function setMenu(open) {
    if (!navToggle || !mobileMenu) return;
    navToggle.setAttribute('aria-expanded', String(open));
    navToggle.setAttribute('aria-label', open ? '关闭菜单' : '打开菜单');
    mobileMenu.hidden = !open;
    document.body.classList.toggle('menu-open', open);
  }

  navToggle?.addEventListener('click', () => {
    setMenu(navToggle.getAttribute('aria-expanded') !== 'true');
  });

  mobileMenu?.querySelectorAll('a').forEach((link) => {
    link.addEventListener('click', () => setMenu(false));
  });

  window.addEventListener('resize', () => {
    if (window.innerWidth > mobileBreakpoint) setMenu(false);
  });

  window.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && navToggle?.getAttribute('aria-expanded') === 'true') {
      setMenu(false);
      navToggle.focus();
    }
  });

  updateHeader();
  window.addEventListener('scroll', updateHeader, { passive: true });

  // Active navigation section.
  const primaryLinks = Array.from(document.querySelectorAll('.primary-nav a[data-nav-link]'));
  const navTargets = primaryLinks
    .map((link) => ({ link, section: document.querySelector(link.getAttribute('href')) }))
    .filter((item) => item.section);

  function updateActiveNav() {
    const probe = window.scrollY + window.innerHeight * 0.38;
    let active = null;
    navTargets.forEach((item) => {
      const top = item.section.getBoundingClientRect().top + window.scrollY;
      if (top <= probe) active = item;
    });
    primaryLinks.forEach((link) => link.removeAttribute('aria-current'));
    if (active && window.scrollY > 220) active.link.setAttribute('aria-current', 'true');
  }

  updateActiveNav();
  window.addEventListener('scroll', updateActiveNav, { passive: true });
  window.addEventListener('resize', updateActiveNav);

  // Scroll reveals.
  const revealItems = Array.from(document.querySelectorAll('[data-reveal]'));
  if (reduceMotion || !('IntersectionObserver' in window)) {
    revealItems.forEach((item) => item.classList.add('is-visible'));
  } else {
    const revealObserver = new IntersectionObserver(
      (entries, observer) => {
        entries.forEach((entry) => {
          if (!entry.isIntersecting) return;
          entry.target.classList.add('is-visible');
          observer.unobserve(entry.target);
        });
      },
      { rootMargin: '0px 0px -4% 0px', threshold: 0.03 }
    );
    revealItems.forEach((item) => revealObserver.observe(item));
  }

  // Duplicate the asset shelf once for a seamless marquee.
  const shelfTrack = document.querySelector('[data-marquee]');
  if (shelfTrack && !reduceMotion) {
    Array.from(shelfTrack.children).forEach((card) => {
      const copy = card.cloneNode(true);
      copy.setAttribute('aria-hidden', 'true');
      copy.querySelectorAll('a, button, input, select, textarea').forEach((control) => {
        control.tabIndex = -1;
      });
      shelfTrack.appendChild(copy);
    });
  }

  // Product tour tabs.
  const tourData = {
    today: {
      step: '01 / 04',
      label: 'TODAY / 今天',
      text: '今天该推进什么、哪篇等你终审、哪些线索刚刚出现——打开工作台，先做最重要的那件事。'
    },
    assets: {
      step: '02 / 04',
      label: 'ASSETS / 资产',
      text: '每一篇资产都有版本、来源和状态。搜索、筛选，再在右侧检视正文与引用，不必在文件夹之间来回找。'
    },
    insights: {
      step: '03 / 04',
      label: 'INSIGHTS / 洞察',
      text: '热点按与你的资产匹配度排序。每条推荐都带解释：你曾在哪篇旧作里说过什么，为什么现在值得写。'
    },
    studio: {
      step: '04 / 04',
      label: 'STUDIO / 创作',
      text: '研究、写作、评审、人工终审依次留痕。事实检查与引用位置清楚可见，通过之后才进入下一步。'
    }
  };

  const tourTabs = Array.from(document.querySelectorAll('.tour-tab'));
  const tourPanel = document.getElementById('tour-panel');
  const tourLabel = document.querySelector('[data-tour-label]');
  const tourStep = document.querySelector('[data-tour-step]');
  const tourText = document.querySelector('[data-tour-text]');
  const tourImages = Array.from(document.querySelectorAll('[data-tour-image]'));

  function activateTour(name, shouldFocus = false) {
    const data = tourData[name];
    if (!data || !tourPanel) return;

    tourTabs.forEach((tab) => {
      const selected = tab.dataset.tour === name;
      tab.setAttribute('aria-selected', String(selected));
      tab.tabIndex = selected ? 0 : -1;
      if (selected) {
        tourPanel.setAttribute('aria-labelledby', tab.id);
        if (shouldFocus) tab.focus();
      }
    });

    tourImages.forEach((image) => {
      const active = image.dataset.tourImage === name;
      image.classList.toggle('is-active', active);
      image.setAttribute('aria-hidden', String(!active));
    });

    if (tourLabel) tourLabel.textContent = data.label;
    if (tourStep) tourStep.textContent = data.step;
    if (tourText) tourText.textContent = data.text;
  }

  tourTabs.forEach((tab, index) => {
    tab.addEventListener('click', () => activateTour(tab.dataset.tour));
    tab.addEventListener('keydown', (event) => {
      let nextIndex = null;
      if (event.key === 'ArrowRight' || event.key === 'ArrowDown') nextIndex = (index + 1) % tourTabs.length;
      if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') nextIndex = (index - 1 + tourTabs.length) % tourTabs.length;
      if (event.key === 'Home') nextIndex = 0;
      if (event.key === 'End') nextIndex = tourTabs.length - 1;
      if (nextIndex === null) return;
      event.preventDefault();
      activateTour(tourTabs[nextIndex].dataset.tour, true);
    });
  });

  document.querySelectorAll('[data-tour-jump]').forEach((link) => {
    link.addEventListener('click', () => activateTour(link.dataset.tourJump));
  });

  // FAQ accordion.
  const faqItems = Array.from(document.querySelectorAll('.faq-item'));

  function setFaqItem(item, open) {
    const trigger = item.querySelector('.faq-trigger');
    const panel = item.querySelector('.faq-panel');
    if (!trigger || !panel) return;
    trigger.setAttribute('aria-expanded', String(open));
    panel.hidden = !open;
    item.classList.toggle('is-open', open);
  }

  faqItems.forEach((item) => {
    const trigger = item.querySelector('.faq-trigger');
    trigger?.addEventListener('click', () => {
      const willOpen = trigger.getAttribute('aria-expanded') !== 'true';
      if (willOpen) {
        faqItems.forEach((other) => setFaqItem(other, false));
      }
      setFaqItem(item, willOpen);
    });
  });

  // Keep all browser-restored accordion states synced with their controls.
  faqItems.forEach((item) => {
    const trigger = item.querySelector('.faq-trigger');
    const panel = item.querySelector('.faq-panel');
    if (!trigger || !panel) return;
    if (panel.hidden) setFaqItem(item, false);
  });
})();
