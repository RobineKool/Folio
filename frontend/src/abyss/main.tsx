// Entry of the new interface. Loaded by ../entry.ts unless the classic interface was chosen.
import {createRoot} from 'react-dom/client';
import './styles/fonts.css';
import './styles/base.css';
import './styles/shell.css';
import './styles/controls.css';
import './styles/overview.css';
import './styles/holding-highlights.css';
import './styles/pages.css';
import './styles/page-data.css';
import './styles/compat.css';
import './styles/file-drop.css';
import './styles/responsive.css';
import './styles/scrollbars.css';
import {App} from './App';

document.documentElement.classList.add('abyss-ui');
createRoot(document.getElementById('root')!).render(<App/>);
