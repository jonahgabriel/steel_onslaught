// Version 1. The three seed fields can be inherited independently in a rematch.
const SteelForge = (() => {
  'use strict';

  // Tint a neutral of given relative luminance along a constant-luminance line.
  // Limit travel to the sRGB gamut before converting to eight-bit channels.
  function paint(hue, luminance, saturation, cap) {
    const rgb = [0, 4, 2].map(offset => {
      const k = (hue / 60 + offset) % 6;
      return Math.max(0, Math.min(1, Math.abs(k - 3) - 1)) ** 2;
    });
    const y = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2];
    const span = saturation * Math.min(cap, luminance / y, (1 - luminance) / (1 - y));
    return '#' + rgb.map(channel => {
      const c = luminance + span * (channel - y);
      const value = c <= .0031308 ? 12.92 * c : 1.055 * c ** (1 / 2.4) - .055;
      return Math.round(value * 255).toString(16).padStart(2, '0');
    }).join('');
  }

  function generate(seed) {
    if (!Number.isInteger(seed) || seed < 0 || seed > 0xffffffff) {
      throw new RangeError('Expected an unsigned 32-bit visual seed');
    }
    // A permutation spreads neighboring palette IDs across both schemes.
    const key = ((seed & 65535) * 40503 + 173) & 65535;
    const palette = key ^ (key >>> 7);
    const dark = (palette & 1) === 1;
    const hue = ((palette >>> 1) & 255) * 360 / 256;
    const harmony = (palette >>> 9) & 7;
    const depth = palette >>> 12;
    const tint = .32 + .023 * depth;
    const accent = hue + [24, 60, 140, 165, 192, 226, 300, 334][harmony];
    const metal = hue + [340, 14, 38, 170][harmony % 4];
    const color = (h, night, day, saturation) => paint(h, dark ? night : day, saturation, dark ? 1 : .56);
    // Keep dark indigos and pale yellows from dominating backgrounds or cover.
    const surface = (night, day, h = hue) => paint(h, dark ? night : day, tint,
      Math.min(.28, dark ? 3.25 * night : 1.55 * (1 - day)));
    const mineral = ['Garnet', 'Copper', 'Ochre', 'Olive', 'Moss', 'Jade',
      'Teal', 'Cobalt', 'Indigo', 'Violet', 'Orchid', 'Rose'][Math.round(hue / 30) % 12];
    const finish = dark ?
      ['Forge', 'Quarry', 'Vault', 'Harbor', 'Spire', 'Depot', 'Works', 'Station'] :
      ['Vellum', 'Atlas', 'Glass', 'Frost', 'Paper', 'Silk', 'Chalk', 'Enamel'];

    const layout = (seed >>> 16) & 255;
    const compact = (layout & 1) === 1;
    const radius = 2 + ((layout >>> 1) & 7);
    const display = ['Rockwell, Georgia, serif', 'ui-monospace, Menlo, Consolas, monospace',
      'system-ui, sans-serif', 'Georgia, serif'][(layout >>> 4) & 3];
    const effects = seed >>> 24;
    return {
      name: mineral + ' ' + finish[harmony],
      scheme: dark ? 'dark' : 'light',
      material: ['brass', 'slate', 'ceramic'][layout % 3],
      density: compact ? 'compact' : 'standard',
      motion: ['dash', 'pulse', 'still'][effects % 3],
      sound: ['bell', 'pluck', 'reed'][Math.floor(effects / 3) % 3],
      tokens: {
        color_background_primary: surface(.007, .905),
        color_background_secondary: surface(.015, .981),
        color_background_elevated: surface(.030, .835),
        color_text_primary: color(hue, .89, .019, .21),
        color_text_secondary: color(hue, .57, .067, .29),
        color_text_disabled: color(hue, .36, .126, .27),
        color_accent_primary: color(accent, .67, .078, .88),
        color_accent_secondary: color(264 + harmony * 5, .58, .086, .83),
        color_status_success: color(133 + depth * 2, .65, .092, .93),
        color_status_warning: color(35 + harmony * 2, .71, .103, .94),
        color_status_error: color(348 + depth * 1.6, .46, .098, .94),
        // A small hue offset distinguishes neighboring palettes after 8-bit rounding.
        color_status_info: color(193 + harmony * 3 + ((palette >>> 1) & 3), .55, .087, .96),
        color_border_default: surface(.070, .646),
        color_border_strong: surface(.215, .218),
        spacing_xs: '0.25rem',
        spacing_sm: compact ? '0.375rem' : '0.5rem',
        spacing_md: compact ? '0.75rem' : '1rem',
        spacing_lg: compact ? '1.125rem' : '1.5rem',
        spacing_xl: compact ? '1.5rem' : '2rem',
        font_family_base: 'system-ui, sans-serif',
        font_size_sm: '0.875rem',
        font_size_md: '1rem',
        font_size_lg: '1.125rem',
        font_weight_normal: '400',
        font_weight_bold: '700',
        border_radius_sm: Math.ceil(radius / 2) + 'px',
        border_radius_md: radius + 'px',
        border_radius_lg: radius * 2 + 'px'
      },
      board: {
        field: surface(.035, .961),
        'field-alt': surface(.018, .831),
        base: surface(.010, .920),
        grid: surface(.235, .29),
        cover: surface(.136, .173, metal),
        'cover-top': surface(.277, .35, metal),
        'cover-edge': surface(.47, .097, metal),
        display
      }
    };
  }

  return Object.freeze({generate});
})();
