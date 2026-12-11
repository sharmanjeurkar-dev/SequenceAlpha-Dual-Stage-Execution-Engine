export function formatInr(value: number | null | undefined, decimals = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return 'N/A';
  }
  const abs = Math.abs(value);
  const formatted = abs.toLocaleString('en-IN', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
  return `${value < 0 ? '-' : ''}₹${formatted}`;
}

export function formatSignedInr(value: number | null | undefined, decimals = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return 'N/A';
  }
  const abs = Math.abs(value).toLocaleString('en-IN', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
  if (value > 0) return `+₹${abs}`;
  if (value < 0) return `-₹${abs}`;
  return `₹${abs}`;
}

export function formatPct(value: number | null | undefined, decimals = 2, signed = true): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return 'N/A';
  }
  const prefix = signed && value > 0 ? '+' : '';
  return `${prefix}${value.toFixed(decimals)}%`;
}

export function formatFeatureValue(value: number | null | undefined, format: string): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return 'N/A';
  }
  switch (format) {
    case 'pct':
      return `${value * 100 >= 0 ? '+' : ''}${(value * 100).toFixed(2)}%`;
    case 'inr':
      return formatInr(value, 2);
    case 'x':
      return `${value.toFixed(2)}x`;
    case 'bps':
      return `${value >= 0 ? '+' : ''}${value.toFixed(2)} bps`;
    case 'z':
      return `${value >= 0 ? '+' : ''}${value.toFixed(2)}σ`;
    default:
      return value.toFixed(3);
  }
}

export function cleanSymbol(symbol: string | null | undefined): string {
  if (!symbol) return '';
  return symbol.replace(/^NSE:/, '');
}
