// Shapes returned by /api/dashboard. Type-only imports: nothing from the classic interface runs here.
import type {Row} from '../main';
import type {Job} from '../Connections';
import type {TagCatalog} from '../CustomTags';

export type {Row, Job, TagCatalog};

export type Source = {id: string; source: string; account: string; as_of: string; fetched_at: string; method: string; warnings: string[]; summary: Record<string, string>};
export type SyncEvent = {id?: string; source: string; name?: string; at: string; status: string; message: string; code?: string};
export type Dashboard = {
  platforms?: {id: string; name: string}[];
  installed_adapters?: string[];
  tag_catalog: TagCatalog;
  market: any;
  valuation: any;
  base: string;
  gross: string;
  net: string;
  liabilities: string;
  missing_valuations: number;
  fx_as_of: string | null;
  holdings: Row[];
  sources: Source[];
  pnl: {percent?: string | null; rate_estimated?: boolean; unrealized: string | null; coverage: string; known_value: string; invested_value: string};
  history: {date: string; net: string; accounts: string[][]}[];
  jobs: Job[];
  events: SyncEvent[];
};

export type Page = 'overview' | 'analysis' | 'collection' | 'sync' | 'adapters' | 'settings';
export const PAGES: Page[] = ['overview', 'analysis', 'collection', 'sync', 'adapters', 'settings'];
