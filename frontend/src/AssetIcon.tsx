import {Banknote, Coins, Gem, Landmark, ReceiptText, Shapes, TrendingUp} from 'lucide-react';
import {AssetBrand, hasAssetBrand} from './AssetBrand';
import {assetIconKey, assetInitials, brands} from './assetBrands';
import {stockTextSymbols} from './stockLogos';

export const assetAccent=(asset:{icon?:string;symbol:string;category:string})=>brands[assetIconKey(asset)]?.[1]||(asset.category==='commodity_fund'?'#b18b49':asset.category==='stock'?'#668ab4':'#598775');
export function AssetIcon({asset}:{asset:{icon?:string;symbol:string;name:string;issuer?:string;category:string}}){
 const key=assetIconKey(asset);
 const Generic=key==='cash'?Banknote:key==='money-fund'?Coins:key==='gold-fund'?Gem:key==='fund'?Landmark:key==='receipt'?ReceiptText:asset.category==='stock'?TrendingUp:Shapes;
 return <span className={'asset-avatar asset-icon '+(asset.category==='cash'?'cash':'')} title={asset.issuer?asset.issuer+' · '+asset.name:asset.name} aria-hidden="true">
  {hasAssetBrand(asset)?<AssetBrand asset={asset} size={22}/>:
   asset.category==='stock' && stockTextSymbols.has(key)?<span className="stock-logo-fallback">{assetInitials(asset)}</span>:
   asset.issuer?<span className="fund-mark">{asset.issuer.slice(0,2)}<Generic size={10}/></span>:<Generic size={19}/>}
 </span>
}
