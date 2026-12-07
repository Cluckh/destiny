// Загальна вкладка: пульт для будь-чого на ПК.
import { h, btn, touchpad, sensSlider, sound } from '../pad.js';

export default {
  id: 'general',
  title: 'Загальне',
  mount(root, link) {
    const key = (k) => () => { link.send({ a: 'key', k }); sound.tick(1000); };
    let held = false;
    const hold = btn('✊ Тримати', (b) => {
      held = !held;
      link.send({ a: held ? 'down' : 'up', b: 'left' });
      b.classList.toggle('on', held);
    });

    const text = h('input', { type: 'text', placeholder: 'Набрати текст на ПК…', enterkeyhint: 'send', autocomplete: 'off', autocorrect: 'off' });
    const sendText = () => {
      if (!text.value) { link.send({ a: 'key', k: 'enter' }); return; }
      link.send({ a: 'text', s: text.value });
      text.value = '';
    };
    text.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); sendText(); } });

    root.append(
      sensSlider(),
      touchpad(link, { hint: ['тягни — курсор · тап — клік', h('br'), 'два пальці — скрол · тап двома — правий клік'] }),
      h('div', { class: 'row' },
        btn('Лівий', () => { link.send({ a: 'click', b: 'left' }); sound.tick(1200); }),
        btn('Подвійний', () => link.send({ a: 'click', b: 'left', x: 2 })),
        btn('Правий', () => link.send({ a: 'click', b: 'right' })),
        hold),
      h('div', { class: 'keys' },
        btn('Esc', key('esc')), btn('↑', key('up')), btn('Tab', key('tab')), btn('⌫', key('backspace')),
        btn('←', key('left')), btn('↓', key('down')), btn('→', key('right')), btn('Enter', key('enter')),
        btn('Alt+Tab', key('alt+tab')), btn('Пробіл', key('space')), btn('F11', key('f11')), btn('⊞ Win', key('win'))),
      h('div', { class: 'row media' },
        btn('🔉', key('voldown')), btn('🔇', key('mute')), btn('🔊', key('volup')),
        btn('⏮', key('prev')), btn('⏯', key('play')), btn('⏭', key('next'))),
      h('div', { class: 'row type' }, text, btn('➤', sendText, 'go')),
    );
  },
};
