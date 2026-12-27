export type WorkspaceTab = 'studio' | 'lab' | 'experiments' | 'knowledge' | 'data';

export interface HealthStatus {
	status: string;
	agent_live: boolean;
	model: string;
	agent_last_error: string | null;
}

export const DEFAULT_SYMBOLS = [
	{ code: 'SPX', label: 'SPX (S&P 500 Index)' },
	{ code: 'QQQ', label: 'QQQ (Nasdaq 100)' },
	{ code: 'SPY', label: 'SPY (S&P 500 ETF)' },
	{ code: 'NDX', label: 'NDX (Nasdaq 100 Index)' },
	{ code: 'RUT', label: 'RUT (Russell 2000)' }
];

export const DEFAULT_KB_STRATEGIES: { slug: string; label: string }[] = [
	{ slug: '_global', label: 'Global (Cross-Strategy)' },
	{ slug: 'naked_put', label: 'Naked Put' },
	{ slug: 'put_credit_spread', label: 'Put Credit Spread' },
	{ slug: 'call_credit_spread', label: 'Call Credit Spread' },
	{ slug: 'iron_condor', label: 'Iron Condor' },
	{ slug: 'short_strangle', label: 'Short Strangle' },
	{ slug: '112_trade', label: '1-1-2 Trade' },
	{ slug: 'ratio_spread', label: 'Ratio Spread' },
	{ slug: 'composite', label: 'Composite Strategy' },
	{ slug: 'custom', label: 'Custom Strategy' }
];

export const KB_DOMAIN_LABELS: Record<string, string> = {
	'00_strategy_general': 'Allgemein',
	'01_setup_and_legs': 'Setup & Legs',
	'02_entry_and_filters': 'Entry & Filter',
	'03_exit_and_rolling': 'Exit & Rolling',
	'04_sizing_and_risk': 'Sizing & Risiko',
	'05_regime_and_stress': 'Regime & Stress',
	'06_custom_policy': 'Custom Policy',
	'07_multi_factor': 'Multi-Faktor'
};

export function formatDomainLabel(slug?: string | null): string {
	if (!slug) return '';
	if (KB_DOMAIN_LABELS[slug]) return KB_DOMAIN_LABELS[slug];
	return slug.replace(/^\d+_/, '').replace(/_/g, ' ');
}

export function formatDateOnly(val?: string | null): string {
	if (!val) return '';
	return String(val).split(/[ T]/)[0];
}

export function parseCsvList(val: string): string[] {
	return val
		.split(',')
		.map((s) => s.trim())
		.filter(Boolean);
}

export function parseLineList(val: string): string[] {
	return val
		.split('\n')
		.map((s) => s.trim())
		.filter(Boolean);
}

export function parseIntList(val: string): number[] {
	return val
		.split(',')
		.map((s) => parseInt(s.trim(), 10))
		.filter((n) => !Number.isNaN(n));
}

export function parseOptionalFloat(v: any): number | null {
	if (v === '' || v === null || v === undefined) return null;
	const n = Number(v);
	return Number.isFinite(n) ? n : null;
}

export function parseOptionalInt(v: any): number | null {
	if (v === '' || v === null || v === undefined) return null;
	const n = Math.trunc(Number(v));
	return Number.isFinite(n) && n >= 1 ? n : null;
}

export function formatCreatedAt(val?: string | null): string {
	if (!val) return '';
	const iso = val.includes('T') ? val : `${val.replace(' ', 'T')}Z`;
	const dt = new Date(iso);
	if (Number.isNaN(dt.getTime())) return val;
	return dt.toLocaleString('de-DE', { dateStyle: 'short', timeStyle: 'short' });
}

export function inferSymbolFromConfig(cfg: any): string | null {
	if (!cfg || typeof cfg !== 'object') return null;
	if (typeof cfg.symbol === 'string' && cfg.symbol.trim()) {
		return cfg.symbol.trim().toUpperCase();
	}
	if (typeof cfg.options_dir === 'string' && cfg.options_dir.trim()) {
		const parts = cfg.options_dir.replace(/\\/g, '/').split('/').filter((p: string) => p && p !== 'parquet');
		if (parts.length > 0) return parts[parts.length - 1].toUpperCase();
	}
	return null;
}
