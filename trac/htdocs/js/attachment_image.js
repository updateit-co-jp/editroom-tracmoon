/* Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

/* Prepare a local upload copy; never change the original file.
 */
(function() {
  "use strict";

  // Accept actual image files, not URLs or HTML from the clipboard.
  // On a mixed clipboard, leave ordinary text pasting to the browser.
  window.tracGetPastedAttachmentImages = function(event, extensions) {
    var data = event.clipboardData;
    if (!data || event.defaultPrevented || data.getData("text/plain"))
      return [];

    var formats = {
      "image/avif": ["avif"], "image/bmp": ["bmp"],
      "image/gif": ["gif"], "image/jpeg": ["jpg", "jpeg"],
      "image/png": ["png"], "image/webp": ["webp"],
      "image/x-icon": ["ico"], "image/vnd.microsoft.icon": ["ico"]
    };
    function images(files) {
      return files.reduce(function(result, file) {
        if (!file || !file.size)
          return result;
        var matches = formats[file.type.toLowerCase()];
        var ext = file.name.includes(".") && file.name.split(".").pop().toLowerCase();
        if (!Array.isArray(matches))
          return result;
        if (matches.includes(ext) && extensions.includes(ext)) {
          result.push(file);
        } else {
          ext = matches.find(function(value) { return extensions.includes(value); });
          if (ext)
            result.push(new File([file], "clipboard." + ext,
                                 {type: file.type, lastModified: file.lastModified}));
        }
        return result;
      }, []);
    }
    // Prefer the items view where available. Do not combine both views:
    // the same clipboard image can be exposed as both an item and a file.
    var files = images(Array.from(data.items || [])
                       .filter(function(item) { return item.kind === "file"; })
                       .map(function(item) { return item.getAsFile(); }));
    return files.length ? files : images(Array.from(data.files || []));
  };

  // Check dimensions before decoding. Only accept ordinary JPEG and PNG
  // with a recognizable header. Reject animated PNG and multi-picture JPEG.
  function dimensions(view, type) {
    var width, height, offset, length;
    if (type === "image/png") {
      if (view.getUint32(0) !== 0x89504e47 ||
          view.getUint32(4) !== 0x0d0a1a0a ||
          view.getUint32(8) !== 13 || view.getUint32(12) !== 0x49484452)
        return;
      width = view.getUint32(16);
      height = view.getUint32(20);
      // acTL must precede the first IDAT. Do not decode 16-bit channels
      // through an 8-bit canvas.
      if (view.getUint8(24) > 8)
        return;
      for (offset = 33; offset + 8 <= view.byteLength; offset += 12 + length) {
        length = view.getUint32(offset);
        var chunk = view.getUint32(offset + 4);
        if (chunk === 0x6163544c) // acTL
          return;
        if (chunk === 0x49444154) // IDAT
          return [width, height];
      }
    } else if (view.getUint16(0) === 0xffd8) {
      for (offset = 2; offset + 4 <= view.byteLength; offset += 2 + length) {
        if (view.getUint8(offset) !== 0xff)
          return;
        var marker = view.getUint8(offset + 1);
        length = view.getUint16(offset + 2);
        if (length < 2 || offset + 2 + length > view.byteLength)
          return;
        if (marker === 0xe2 && view.getUint32(offset + 4) === 0x4d504600)
          return; // MPF
        if (marker >= 0xc0 && marker <= 0xc2) {
          if (length < 8 || view.getUint8(offset + 4) !== 8)
            return;
          height = view.getUint16(offset + 5);
          width = view.getUint16(offset + 7);
        }
        if (marker === 0xda) // start of scan
          return [width, height];
      }
    }
  }

  function safeSize(width, height) {
    return width > 0 && height > 0 && width <= 16384 && height <= 16384 &&
           width * height <= 25000000;
  }

  // maxBytes limits an attachment, maxSide limits an inline preview.
  // Unsupported files and unsuccessful attempts return the identical File.
  window.tracOptimizeAttachmentImage = async function(file, options) {
    var limit = options.maxBytes >= 0 ? options.maxBytes : Infinity;
    var side = options.maxSide > 0 ? options.maxSide : Infinity;
    var type = /\.png$/i.test(file.name) ? "image/png" :
               /\.jpe?g$/i.test(file.name) ? "image/jpeg" : null;
    if (!type || (file.type && file.type !== type) || !limit ||
        (file.size <= limit && side === Infinity) ||
        !file.size || file.size > 32 * 1024 * 1024 ||
        !window.createImageBitmap || !file.arrayBuffer)
      return file;

    var stopped = false, timer;
    async function optimize() {
      var header = await file.slice(0, 512 * 1024).arrayBuffer();
      var size = dimensions(new DataView(header), type);
      if (stopped || !size || !safeSize(size[0], size[1]) ||
          (file.size <= limit && Math.max(size[0], size[1]) <= side))
        return file;

      var image = await createImageBitmap(file, {imageOrientation: "from-image"});
      var canvas;
      try {
        if (stopped || !safeSize(image.width, image.height))
          return file;
        canvas = document.createElement("canvas");
        var context = canvas.getContext("2d");
        var longest = Math.max(image.width, image.height);
        var edge = Math.min(longest, side);
        var qualities = type === "image/jpeg" ? [0.9, 0.78, 0.66] : [undefined];
        // First try the requested dimensions. Estimate smaller sizes from
        // the measured output, sampling the original on every attempt.
        for (var step = 0; step < 6 && !stopped; step++) {
          canvas.width = Math.max(1, Math.round(image.width * edge / longest));
          canvas.height = Math.max(1, Math.round(image.height * edge / longest));
          context.imageSmoothingQuality = "high";
          context.drawImage(image, 0, 0, canvas.width, canvas.height);
          var blob;
          for (var quality of qualities) {
            blob = await new Promise(function(resolve) {
              canvas.toBlob(resolve, type, quality);
            });
            if (stopped || !blob || !blob.size || blob.type !== type)
              return file;
            if (blob.size <= limit) {
              // Re-encoding can enlarge an already compact image.
              if (blob.size >= file.size)
                return file;
              return new File([blob], file.name, {type: type,
                                                  lastModified: file.lastModified});
            }
          }
          if (edge <= 128)
            break; // Don't turn a useful attachment into a tiny thumbnail.
          edge = Math.max(128, Math.floor(edge * Math.sqrt(limit / blob.size) * 0.95));
        }
        return file;
      } finally {
        image.close();
        if (canvas)
          canvas.width = canvas.height = 0;
      }
    }

    try {
      var timeout = new Promise(function(resolve) {
        timer = setTimeout(function() {
          stopped = true;
          resolve(file);
        }, 12000);
      });
      return await Promise.race([optimize(), timeout]);
    } catch (error) {
      return file;
    } finally {
      clearTimeout(timer);
    }
  };
})();
