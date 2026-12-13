import {AssetBrand, hasAssetBrand} from '../../AssetBrand';
import {assetIconKey, assetInitials, type IconAsset} from '../../assetBrands';

export function AssetTile({asset, size = 22, imprint = false}: {asset: IconAsset; size?: number; imprint?: boolean}) {
  const key = assetIconKey(asset), known = hasAssetBrand(asset);
  const cash = asset.category === 'cash' || key === 'cash';
  const title = asset.issuer ? asset.issuer + ' · ' + asset.name : asset.name;
  return <span className={(imprint ? 'asset-imprint' : 'asset-tile') + (known ? '' : cash ? ' cash' : ' fund') + (!known && asset.category === 'stock' ? ' ticker' : '')} title={imprint ? undefined : title} aria-hidden="true">
    {known ? <AssetBrand asset={asset} size={size}/> : cash ? '$' : assetInitials(asset)}
  </span>;
}
