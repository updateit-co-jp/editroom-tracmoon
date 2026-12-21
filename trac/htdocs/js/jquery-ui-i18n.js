/* Copyright (C) 2003-2026 Edgewall Software
 * Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

jQuery(function($){
  // TRANSLATOR: Format in month heading in the datepicker, extracts yearSuffix
  // and showMonthAfterYear
  var formatMonth = _("$month$year");
  $.datepicker.setDefaults({
    // TRANSLATOR: Link that closes the datepicker
    closeText: _("Done"),
    // TRANSLATOR: Link to the previous month in the datepicker
    prevText: _("Prev"),
    // TRANSLATOR: Link to the next month in the datepicker
    nextText: _("Next"),
    // TRANSLATOR: Link to the current day in the datepicker
    currentText: _("Today"),
    monthNames: jquery_ui.month_names.wide,
    monthNamesShort: jquery_ui.month_names.abbreviated,
    dayNames: jquery_ui.day_names.wide,
    dayNamesShort: jquery_ui.day_names.abbreviated,
    dayNamesMin: jquery_ui.day_names.narrow,
    // TRANSLATOR: Heading for the week-of-the-year column in the datepicker
    weekHeader: _("Wk"),
    yearSuffix: $.format(formatMonth, {month: '', year: ''}),
    dateFormat: jquery_ui.date_format,
    firstDay: jquery_ui.first_week_day,
    isRTL: false,
    showButtonPanel: true,
    showMonthAfterYear: formatMonth.indexOf('$month') >
                        formatMonth.indexOf('$year')
  });
  $.timepicker.setDefaults({
    // TRANSLATOR: Heading of the standalone timepicker
    timeOnlyTitle: _("Choose Time"),
    // TRANSLATOR: Time selector label
    timeText: _("Time"),
    // TRANSLATOR: Time labels in the timepicker
    hourText: _("Hour"), minuteText: _("Minute"), secondText: _("Second"),
    timezoneText: _("Time Zone"),
    // TRANSLATOR: Link to pick the current time in the timepicker
    currentText: _("Now"),
    // TRANSLATOR: Link that closes the timepicker
    closeText: _("Done"),
    timeFormat: jquery_ui.time_format,
    separator: jquery_ui.timepicker_separator,
    timezone: jquery_ui.default_timezone,
    showTimezone: jquery_ui.show_timezone,
    timezoneList: jquery_ui.timezone_list,
    timezoneIso8601: jquery_ui.timezone_iso8601,
    ampm: jquery_ui.ampm,
    amNames: jquery_ui.period_names.am,
    pmNames: jquery_ui.period_names.pm,
    showSecond: true
  });

  // Plugins loading only the legacy assets still use these field classes.
  if (!window.TracDatePicker) {
    $(".trac-datepicker:not([readonly])")
      .prop("autocomplete", "off").datepicker();
    var goToToday = $.datepicker._gotoToday;
    $.datepicker._gotoToday = function(id) {
      goToToday.call(this, id);
      this._selectDate(id);
    };
    $(".trac-datetimepicker:not([readonly])")
      .prop("autocomplete", "off").datetimepicker();
  }
});
