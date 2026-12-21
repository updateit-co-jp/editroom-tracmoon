/* Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

(() => {
  const config = trac_date_picker;
  const dateTokens = {yy: "Y", y: "y", MM: "F", M: "M",
                      mm: "m", m: "n", dd: "d", d: "j"};
  const timeTokens = {HH: "H", H: "H", hh: "G", h: "h", mm: "i", m: "i",
                      ss: "S", s: "s", TT: "K", tt: "K", Z: ""};
  const pickers = new Map();
  const attached = new WeakSet();

  function formatPattern(pattern, tokens) {
    return pattern.replace(/([A-Za-z])\1*/g, token =>
      tokens[token] ?? token.replace(/./g, "\\$&"));
  }

  function offsetLabel(offset) {
    const minutes = Math.abs(offset);
    const hours = String(Math.floor(minutes / 60)).padStart(2, "0");
    return (offset < 0 ? "-" : "+") + hours + ":" +
           String(minutes % 60).padStart(2, "0");
  }

  function today(offset) {
    // The calendar uses local Date fields to represent Trac's wall time.
    const now = new Date(Date.now() + offset * 60000);
    return new Date(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(),
                    now.getUTCHours(), now.getUTCMinutes(), now.getUTCSeconds());
  }

  function createPicker(withTime) {
    const withZone = withTime && config.show_timezone;
    const dateFormat = formatPattern(config.date_format, dateTokens);
    const dateTimeFormat = withTime ? dateFormat +
      formatPattern(config.timepicker_separator, {}) +
      formatPattern(config.time_format, timeTokens) : dateFormat;
    // Keep manual and relative input in the real field. Flatpickr owns a
    // separate input so opening or closing cannot normalize submitted text.
    const draft = document.createElement("input");
    let input, zone;
    let returningFocus = false;

    function applyValue(value) {
      if (!value || input.disabled || input.readOnly)
        return;
      if (zone)
        value += offsetLabel(Number(zone.value));
      if (input.value === value)
        return;
      input.value = value;
      input.dispatchEvent(new Event("input", {bubbles: true}));
      input.dispatchEvent(new Event("change", {bubbles: true}));
    }

    function createActions(calendar) {
      const actions = document.createElement("div");
      actions.className = "trac-date-picker-actions";
      if (withZone) {
        zone = document.createElement("select");
        zone.setAttribute("aria-label", _("Time Zone"));
        zone.addEventListener("change", () => applyValue(draft.value));
        actions.append(zone);
      }
      const current = document.createElement("button");
      current.type = "button";
      current.textContent = withTime ? _("Now") : _("Today");
      current.addEventListener("click", () => {
        calendar.setDate(today(zone ? Number(zone.value) : config.default_timezone),
                         true);
        applyValue(draft.value);
        calendar.close();
      });
      const done = document.createElement("button");
      done.type = "button";
      done.textContent = _("Done");
      done.addEventListener("click", () => calendar.close());
      actions.append(current, done);
      calendar.calendarContainer.append(actions);
      calendar.pluginElements.push(...actions.children);
      actions.addEventListener("keydown", event => {
        // Let the browser handle buttons and the offset selector.
        if (event.key !== "Escape")
          event.stopPropagation();
      });
      calendar.calendarContainer.addEventListener("keydown", event => {
        if (event.key === "Tab" && event.shiftKey &&
            (calendar.daysContainer.contains(event.target) ||
             event.target === calendar.hourElement)) {
          event.preventDefault();
          event.stopPropagation();
          input.focus();
        }
      }, true);
    }

    const calendar = flatpickr(draft, {
      clickOpens: false,
      enableTime: withTime,
      enableSeconds: withTime,
      defaultHour: 0,
      minuteIncrement: 1,
      time_24hr: !config.ampm,
      dateFormat: dateTimeFormat,
      ariaDateFormat: dateFormat,
      now: today(config.default_timezone),
      errorHandler: error => {
        // Relative or invalid manual text is parsed by Trac on submission.
        if (!error.message.startsWith("Invalid date provided:"))
          throw error;
      },
      locale: {
        firstDayOfWeek: config.first_week_day,
        months: {longhand: config.month_names.wide,
                 shorthand: config.month_names.abbreviated},
        weekdays: {longhand: config.day_names.wide,
                   shorthand: config.day_names.abbreviated},
        amPM: [config.period_names.am[0], config.period_names.pm[0]],
        yearAriaLabel: _("Year"),
        monthAriaLabel: _("Month"),
        hourAriaLabel: _("Hour"),
        minuteAriaLabel: _("Minute"),
      },
      onReady: (_dates, _value, instance) => createActions(instance),
      onClose: () => {
        if (calendar.calendarContainer.contains(document.activeElement)) {
          returningFocus = true;
          input.focus();
          returningFocus = false;
        }
      },
      onValueUpdate: (_dates, value) => {
        if (calendar.isOpen)
          applyValue(value);
      },
    });

    function open(field) {
      if (returningFocus || field.disabled || field.readOnly ||
          (calendar.isOpen && input === field))
        return;
      if (calendar.isOpen)
        calendar.close();
      input = field;
      let value = input.value.trim();
      let offset = config.default_timezone;
      if (zone) {
        const suffix = /(Z|([+-])(\d\d):?(\d\d))$/.exec(value);
        if (suffix) {
          value = value.slice(0, suffix.index);
          offset = suffix[1] === "Z" ? 0 : (suffix[2] === "-" ? -1 : 1) *
                   (Number(suffix[3]) * 60 + Number(suffix[4]));
        }
        const offsets = new Set(config.timezone_list.map(item => item.value));
        offsets.add(offset);
        zone.replaceChildren(...Array.from(offsets).sort((a, b) => a - b)
          .map(minutes => new Option(offsetLabel(minutes), String(minutes))));
        zone.value = String(offset);
      }
      calendar.setDate(value, false);
      if (!draft.value)
        calendar.jumpToDate(today(offset));
      calendar.set({ignoredFocusElements: [input], positionElement: input});
      calendar.open();
    }

    return {calendar, open};
  }

  function attach(input, withTime) {
    if (input.readOnly || attached.has(input))
      return;
    attached.add(input);
    input.autocomplete = "off";
    const open = () => {
      if (!pickers.has(withTime))
        pickers.set(withTime, createPicker(withTime));
      const picker = pickers.get(withTime);
      picker.open(input);
      return picker.calendar;
    };
    input.addEventListener("focus", open);
    input.addEventListener("click", open);
    input.addEventListener("keydown", event => {
      if (event.key === "Escape") {
        pickers.get(withTime)?.calendar.close();
      } else if (event.key === "ArrowDown") {
        event.preventDefault();
        const calendar = open();
        (calendar.selectedDateElem || calendar.todayDateElem ||
          calendar.days.querySelector(".flatpickr-day:not(.prevMonthDay)"))?.focus();
      }
    });
  }

  window.TracDatePicker = {attach};
  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll(".trac-datepicker, .trac-datetimepicker")
      .forEach(input => attach(input, input.classList.contains("trac-datetimepicker")));
  }, {once: true});
})();
