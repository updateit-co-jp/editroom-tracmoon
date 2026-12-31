/* Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

// trac moon GitHub Pages — progressive enhancements.
// The site works without this script: the menu links stay reachable and the
// code blocks can still be selected by hand.
(function () {
  'use strict';

  var header = document.querySelector('[data-header]');
  var toggle = document.querySelector('[data-menu-toggle]');
  var menu = document.getElementById('site-nav');
  if (header && toggle && menu) {
    var setMenu = function (open) {
      header.classList.toggle('is-open', open);
      toggle.setAttribute('aria-expanded', String(open));
      if (open) {
        menu.scrollTop = 0;
      }
    };
    toggle.addEventListener('click', function () {
      setMenu(!header.classList.contains('is-open'));
    });
    header.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && header.classList.contains('is-open') &&
          toggle.offsetWidth) {
        setMenu(false);
        toggle.focus();
      }
    });
    // Tab can otherwise leave a partially visible link cut off at the edge.
    menu.addEventListener('focusin', function (event) {
      if (toggle.offsetWidth && event.target.matches('a:focus-visible')) {
        event.target.scrollIntoView({ block: 'nearest', behavior: 'instant' });
      }
    });
    var closeOutside = function (event) {
      if (header.classList.contains('is-open') &&
          !menu.contains(event.target) && !toggle.contains(event.target)) {
        setMenu(false);
      }
    };
    document.addEventListener('focusin', closeOutside);
    document.addEventListener('click', closeOutside);
  }

  var group = document.querySelector('[data-nav-group]');
  var groupToggle = document.querySelector('[data-nav-group-toggle]');
  if (group && groupToggle) {
    var compact = window.matchMedia('(max-width: 1023px)');
    var preview = false;
    var setGroup = function (open, fromHover) {
      preview = !!fromHover;
      group.classList.toggle('is-open', open);
      groupToggle.setAttribute('aria-expanded', String(open || compact.matches));
    };
    var resetGroup = function () {
      setGroup(false);
    };
    compact.addEventListener('change', resetGroup);
    resetGroup();

    // Hover previews the links. Clicking the button keeps them open.
    group.addEventListener('pointerenter', function (event) {
      if (event.pointerType === 'mouse' && !compact.matches &&
          !group.classList.contains('is-open')) {
        setGroup(true, true);
      }
    });
    group.addEventListener('pointerleave', function () {
      if (preview && !group.querySelector('.nav-group-menu:focus-within')) {
        setGroup(false);
      }
    });
    groupToggle.addEventListener('click', function () {
      if (!compact.matches) {
        setGroup(preview || !group.classList.contains('is-open'));
      }
    });
    var dismissGroup = function (event) {
      if (group.classList.contains('is-open') && !group.contains(event.target)) {
        setGroup(false);
      }
    };
    document.addEventListener('click', dismissGroup);
    document.addEventListener('focusin', dismissGroup);
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && group.classList.contains('is-open')) {
        if (group.contains(document.activeElement)) {
          groupToggle.focus();
        }
        setGroup(false);
      }
    });
    group.classList.add('is-managed');
  }

  var english = document.documentElement.lang === 'en';

  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text);
    }
    // Fallback for non-secure contexts (for example plain http on a LAN).
    return new Promise(function (resolve, reject) {
      var area = document.createElement('textarea');
      area.value = text;
      area.setAttribute('readonly', '');
      area.style.position = 'fixed';
      area.style.opacity = '0';
      document.body.appendChild(area);
      area.select();
      var ok = false;
      try {
        ok = document.execCommand('copy');
      } catch (e) {
        ok = false;
      }
      document.body.removeChild(area);
      return ok ? resolve() : reject(new Error('copy failed'));
    });
  }

  document.querySelectorAll('[data-copy]').forEach(function (button) {
    var label = button.textContent;
    button.addEventListener('click', function () {
      var target = document.getElementById(button.getAttribute('data-copy'));
      if (!target) {
        return;
      }
      copyText(target.textContent).then(
        function () { button.textContent = english ? 'Copied' : 'コピーしました'; },
        function () { button.textContent = english ? 'Copy failed' : 'コピーできませんでした'; }
      ).then(function () {
        window.setTimeout(function () { button.textContent = label; }, 1800);
      });
    });
  });
})();
