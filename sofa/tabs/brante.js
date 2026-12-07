// The Life and Suffering of Sir Brante — той самий пульт, що був у sofa_remote.py:
// тачпад, великі зони ◀ ▶ для сцен, Esc, лупа Windows і звуковий «тік».
import { h, btn, touchpad, sensSlider, sound } from '../pad.js';

export default {
  id: 'brante',
  title: 'Sir Brante',
  mount(root, link, app) {
    const zone = (label, k, freq) => {
      const el = h('div', { class: 'zone' }, label);
      const hit = (e) => {
        e.preventDefault();
        link.send({ a: 'key', k });
        sound.tick(freq);
        el.classList.add('hit');
        setTimeout(() => el.classList.remove('hit'), 60);
      };
      el.addEventListener('touchstart', hit, { passive: false });
      el.addEventListener('mousedown', hit);
      return el;
    };

    const mag = btn('🔍', () => link.send({ a: 'mag' }));
    app.onState((st) => mag.classList.toggle('on', !!st.mag));
    const snd = btn(sound.on() ? '🔈' : '🔇', (b) => { b.textContent = sound.toggle() ? '🔈' : '🔇'; });

    root.classList.add('brante');
    root.append(
      sensSlider(),
      touchpad(link, { hint: ['тягни — курсор · тап — клік', h('br'), 'два пальці — скрол'], rightTap: false, hscroll: false }),
      h('div', { class: 'nav' }, zone('◀', 'left', 440), zone('▶', 'right', 880)),
      h('div', { class: 'row' },
        btn('Клік', () => { link.send({ a: 'click', b: 'left' }); sound.tick(1200); }),
        btn('Esc', () => link.send({ a: 'key', k: 'esc' })),
        btn('−', () => link.send({ a: 'zoom', d: -1 })),
        mag,
        btn('+', () => link.send({ a: 'zoom', d: 1 })),
        snd),
    );
  },
};
