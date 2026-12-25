import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  cleanSymbol,
  formatFeatureValue,
  formatInr,
  formatPct,
  formatSignedInr,
} from '../src/utils/format.ts';

test('rupee labels group lakhs and render signs consistently', () => {
  assert.equal(formatInr(-1234567.89), '-₹12,34,567.89');
  assert.equal(formatInr(1234.6, 0), '₹1,235');
  assert.equal(formatSignedInr(500), '+₹500.00');
  assert.equal(formatSignedInr(-500), '-₹500.00');
  assert.equal(formatSignedInr(0), '₹0.00');
});

test('P&L percentages are already in percent units', () => {
  assert.equal(formatPct(2.5), '+2.50%');
  assert.equal(formatPct(2.5, 1, false), '2.5%');
  assert.equal(formatPct(-2.5, 1, false), '-2.5%');
  assert.equal(formatPct(0), '0.00%');
});

test('features display the units expected by dashboard charts', () => {
  for (const [value, unit, label] of [
    [0.025, 'pct', '+2.50%'],
    [-0.025, 'pct', '-2.50%'],
    [125000, 'inr', '₹1,25,000.00'],
    [1.5, 'x', '1.50x'],
    [-12.5, 'bps', '-12.50 bps'],
    [0.5, 'z', '+0.50σ'],
    [1.23456, 'raw', '1.235'],
  ]) {
    assert.equal(formatFeatureValue(value, unit), label, unit);
  }
});

test('missing numeric values use a placeholder instead of displaying zero or NaN', () => {
  for (const value of [null, undefined, NaN]) {
    assert.equal(formatInr(value), 'N/A');
    assert.equal(formatSignedInr(value), 'N/A');
    assert.equal(formatPct(value), 'N/A');
    assert.equal(formatFeatureValue(value, 'pct'), 'N/A');
  }
});

test('ticker labels strip the exchange prefix and retain the listing series', () => {
  assert.equal(cleanSymbol('NSE:ACME-HOLDINGS-BE'), 'ACME-HOLDINGS-BE');
  assert.equal(cleanSymbol('ACME-EQ'), 'ACME-EQ');
  assert.equal(cleanSymbol('BSE:ACME'), 'BSE:ACME');
  assert.equal(cleanSymbol(null), '');
});
