import {useState} from 'react';
import './assetBrand.css';
import {assetIconKey, assetInitials, brandPaths, brands, stockLogo, stockLogoBackground, type IconAsset} from './assetBrands';

/** Local artwork and explicit typographic badges, never remote images. */
export function AssetBrand({asset, size = 22}: {asset: IconAsset; size?: number}) {
  const src = stockLogo(asset);
  const [failed, setFailed] = useState<string>();
  if (src && failed !== src) return <img className="stock-logo" src={src} width={size} height={size} style={{backgroundColor: stockLogoBackground(asset)}} alt="" decoding="async" onError={() => setFailed(src)}/>;
  if (src) return <span className="stock-logo-fallback">{assetInitials(asset)}</span>;
  const key = assetIconKey(asset), brand = Object.hasOwn(brands, key) ? brands[key] : undefined;
  if (brand && brandPaths[key]?.length) return <svg className="brand-shape" viewBox="0 0 24 24" width={size} height={size} fill={brand[1]} focusable="false">{brandPaths[key].map((d, i) => <path key={i} d={d}/>)}</svg>;
  if (key === 'msft') return <svg viewBox="0 0 24 24" width={size} height={size} focusable="false"><path fill="#f25022" d="M1 1h10v10H1z"/><path fill="#7fba00" d="M13 1h10v10H13z"/><path fill="#00a4ef" d="M1 13h10v10H1z"/><path fill="#ffb900" d="M13 13h10v10H13z"/></svg>;
  if (key === 'orcl') return <svg viewBox="0 0 32 24" width={size + 4} height={size} focusable="false"><rect x="2" y="6" width="28" height="12" rx="6" fill="none" stroke="#c74634" strokeWidth="3"/></svg>;
  if (key === 'amzn') return <svg viewBox="0 0 24 24" width={size} height={size} focusable="false"><text x="12" y="17" textAnchor="middle" fontFamily="Georgia, serif" fontSize="24" fontWeight="bold" fill="#232f3e">a</text><path d="M3 19q8 6 18-1m-4 0h4v4" fill="none" stroke="#e99a19" strokeWidth="1.5"/></svg>;
  if (key === 'usdc' || key === 'usd1') return <svg viewBox="0 0 24 24" width={size} height={size} focusable="false"><circle cx="12" cy="12" r="11" fill={key === 'usdc' ? '#2775ca' : '#303847'}/><text x="12" y="17" textAnchor="middle" fontSize={key === 'usdc' ? '17' : '12'} fontWeight="bold" fill="white">{key === 'usdc' ? '$' : '$1'}</text></svg>;
  // These are local identifier badges, not reproductions of company logos.
  const badge = key === 'tsm' ? 'TSMC' : key.startsWith('brk.') ? key.toUpperCase() : null;
  if (badge) return <svg viewBox="0 0 40 24" width={size + 10} height={size} focusable="false"><text x="20" y="17" textAnchor="middle" fontFamily="Arial, sans-serif" fontWeight="bold" fontSize="12" fill={key === 'tsm' ? '#b52d35' : '#314e73'}>{badge}</text></svg>;
  return null;
}

export function hasAssetBrand(asset: IconAsset) {
  const key = assetIconKey(asset);
  return !!stockLogo(asset) || (Object.hasOwn(brandPaths, key) && !!brandPaths[key]?.length) || ['msft', 'orcl', 'amzn', 'usdc', 'usd1', 'tsm', 'brk.a', 'brk.b'].includes(key);
}
