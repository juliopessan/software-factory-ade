// GitHub shows the T3 Code app with T3's own mark, so this one does not follow our brand.
import appIconUrl from "../../../../assets/prod/logo.svg";

export function T3AppIcon(props: { readonly className?: string }) {
  return <img src={appIconUrl} alt="" className={props.className} />;
}
