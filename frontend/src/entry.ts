import {fallBackOnce, readUiChoice} from './uiPreference';

// Each interface is its own chunk with its own stylesheets, so the two never style each other.
const choice = readUiChoice();
if (choice === 'classic') {
  void import('./main');
} else {
  import('./abyss/main').catch((error: unknown) => {
    console.error('新界面加载失败，改为打开经典界面。', error);
    fallBackOnce();
  });
}
