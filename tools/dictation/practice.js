(() => {
  const article = document.querySelector('.letter-body');
  const anchor = document.querySelector('.letter-anchor');
  if (article && anchor) {
    let scheduled = false;
    function updatePinned() {
      scheduled = false;
      const top = parseFloat(getComputedStyle(article).top) || 0;
      article.classList.toggle('is-pinned', anchor.getBoundingClientRect().bottom < top);
    }
    function schedulePinned() {
      if (!scheduled) { scheduled = true; requestAnimationFrame(updatePinned); }
    }
    window.addEventListener('scroll', schedulePinned, {passive: true});
    window.addEventListener('resize', schedulePinned);
    updatePinned();
  }
  const slots = [], inputs = [], rows = [], checks = [], expected = [];
  const contractions = {"I'm": "I am", "you're": "you are", "we're": "we are", "they're": "they are", "I've": "I have", "you've": "you have", "we've": "we have", "they've": "they have", "I'll": "I will", "you'll": "you will", "he'll": "he will", "she'll": "she will", "it'll": "it will", "we'll": "we will", "they'll": "they will", "isn't": "is not", "aren't": "are not", "wasn't": "was not", "weren't": "were not", "haven't": "have not", "hasn't": "has not", "hadn't": "had not", "don't": "do not", "doesn't": "does not", "didn't": "did not", "won't": "will not", "can't": "cannot", "couldn't": "could not", "shouldn't": "should not", "wouldn't": "would not", "mustn't": "must not", "needn't": "need not", "let's": "let us"};
  Object.assign(contractions, JSON.parse(document.querySelector('.letter').dataset.contractions || '{}'));
  function expandContractions(value) {
    return value.replace(/[A-Za-z]+(?:'[A-Za-z]+)+/g, word => {
      if (contractions[word]) return contractions[word];
      const lower = word.toLowerCase();
      if (!contractions[lower]) return word;
      const full = contractions[lower];
      return /^[A-Z]/.test(word) ? full[0].toUpperCase() + full.slice(1) : full;
    });
  }
  // Normalize symbol variants and the accepted Internet/internet spelling variant.
  function normalizeAnswer(value) {
    const punctuation = {'，': ',', '。': '.', '、': ',', '：': ':', '；': ';', '！': '!', '？': '?', '‘': "'", '’': "'", '“': '"', '”': '"', '（': '(', '）': ')', '【': '[', '】': ']', '［': '[', '］': ']'};
    return expandContractions(Array.from(value, char => {
      if (punctuation[char] !== undefined) return punctuation[char];
      const code = char.codePointAt(0);
      if (code >= 0xff01 && code <= 0xff5e && !/[A-Za-z0-9]/.test(String.fromCodePoint(code - 0xfee0))) {
        return String.fromCodePoint(code - 0xfee0);
      }
      return char;
    }).join('').replace(/\bInternet\b/g, 'internet'));
  }
  const tableBody = document.querySelector('#practice-rows');

  function makeSlot(answer, key, editable) {
    const slot = document.createElement('span');
    slot.className = 'mask-slot covered';
    slot.dataset.key = key;
    const button = document.createElement('button');
    button.type = 'button'; button.className = 'mask-answer';
    button.textContent = answer;
    button.setAttribute('aria-label', '显示或遮蔽订正答案');
    button.setAttribute('aria-pressed', 'false');
    function toggle() {
      slot.classList.toggle('covered');
      button.setAttribute('aria-pressed', String(!slot.classList.contains('covered')));
    }
    button.addEventListener('click', toggle);
    slot.append(button); slots.push(slot);
    if (editable) {
      const input = document.createElement('input');
      input.className = 'mask-input'; input.type = 'text';
      input.setAttribute('aria-label', '输入第' + (inputs.length + 1) + '处自主订正');
      input.autocomplete = 'off'; input.spellcheck = false;
      const index = inputs.length;
      const pen = document.createElement('button');
      pen.type = 'button'; pen.className = 'edit-toggle'; pen.textContent = '✎';
      pen.setAttribute('aria-label', '编辑第' + (index + 1) + '处订正');
      pen.setAttribute('aria-pressed', 'false');
      function resize() {
        const measure = document.createElement('span');
        measure.style.cssText = 'position:absolute;visibility:hidden;white-space:pre;font:inherit';
        measure.textContent = input.value || ' ';
        slot.append(measure);
        input.style.width = Math.max(18, measure.getBoundingClientRect().width + 8) + 'px';
        measure.remove();
      }
      function edit() {
        slots.forEach(other => { if (other !== slot && other.finish && other.classList.contains('editing')) other.finish(); });
        slot.classList.add('editing');
        pen.setAttribute('aria-label', '完成第' + (index + 1) + '处订正');
        pen.textContent = '✓'; pen.setAttribute('aria-pressed', 'true');
        resize(); input.focus();
      }
      function finish() {
        slot.classList.remove('editing');
        slot.classList.toggle('has-attempt', Boolean(input.value));
        attemptView.textContent = input.value;
        attemptView.title = '点击查看标准答案';
        attemptView.setAttribute('aria-label', '点击切换标准答案与自主订正');
        pen.textContent = '✎'; pen.setAttribute('aria-pressed', 'false');
        pen.setAttribute('aria-label', '编辑第' + (index + 1) + '处订正');
      }
      const attemptView = document.createElement('button');
      attemptView.type = 'button'; attemptView.className = 'attempt-view';
      attemptView.setAttribute('aria-label', '切换标准答案与自主订正');
      attemptView.addEventListener('click', () => {
        slot.classList.remove('has-attempt');
        slot.classList.remove('covered');
      });
      pen.addEventListener('click', () => {
        if (slot.classList.contains('editing')) finish(); else edit();
      });
      slot.edit = edit; slot.finish = finish;
      slot.pen = pen;
      slot.append(attemptView);
      input.addEventListener('input', resize);
      input.addEventListener('keydown', event => {
        if (event.key === 'Enter' && !event.isComposing) {
          event.preventDefault();
          finish();
          const next = inputs[index + 1];
          if (next) {
            next.parentElement.edit();
          } else {
            input.blur(); document.querySelector('#collect-answers').focus();
          }
        }
        if (event.key === 'Escape') { finish(); pen.focus(); }
      });
      slot.append(input); inputs.push(input);
    }
    return slot;
  }
  const articleId = document.title;
  document.querySelectorAll('.letter .fix').forEach((fix, index) => {
    const match = fix.textContent.match(/^√\[([\s\S]*)\]$/);
    if (!match) return;
    const answer = match[1];
    const slot = makeSlot(answer, articleId + ':' + index, true);
    const number = document.createElement('sup');
    number.className = 'correction-number'; number.textContent = inputs.length;
    number.setAttribute('aria-label', '第' + inputs.length + '处订正');
    fix.textContent = ''; fix.append(number, slot.pen, document.createTextNode('['), slot, document.createTextNode(']'));
    const row = document.createElement('tr');
    const attempt = document.createElement('td'); attempt.className = 'student-answer';
    const firstError = document.createElement('td');
    firstError.className = 'first-error';
    const previous = fix.previousSibling;
    let node = previous;
    while (node && node.nodeType === 3 && !node.textContent.trim()) node = node.previousSibling;
    firstError.textContent = fix.dataset.original !== undefined
      ? fix.dataset.original
      : (node && node.nodeType === 1 && node.tagName === 'DEL' ? node.textContent : '（漏写）');
    const correct = document.createElement('td');
    correct.append(makeSlot(answer, articleId + ':table:' + index, false));
    const check = document.createElement('td');
    check.className = 'answer-check';
    check.setAttribute('aria-live', 'polite');
    const numberCell = document.createElement('td');
    numberCell.className = 'correction-number-cell'; numberCell.textContent = inputs.length;
    row.append(numberCell, attempt, firstError, correct, check);
    tableBody.append(row); rows.push(attempt); checks.push(check); expected.push(answer);
  });
  document.querySelector('#collect-answers').addEventListener('click', () => {
    inputs.forEach((input, index) => {
      rows[index].textContent = input.value;
      input.parentElement.finish();
      const correct = normalizeAnswer(input.value) === normalizeAnswer(expected[index]);
      checks[index].textContent = correct ? '✓' : '✗';
      checks[index].title = correct ? '订正正确' : '请核对拼写、大小写、空格及标点；点击本行正确答案遮块查看';
      checks[index].style.color = correct ? '#17633a' : '#b42318';
      checks[index].setAttribute('aria-label', correct ? '正确' : '错误');
    });
    document.querySelector('#practice-status').textContent = '已将自主订正填写到下表。';
  });
  const eye = document.querySelector('#toggle-masks');
  eye.addEventListener('click', () => {
    const reveal = slots.some(slot => slot.classList.contains('covered'));
    slots.forEach(slot => {
      slot.classList.toggle('covered', !reveal);
      // Global reveal must reveal the actual answer even on edited slots.
      if (slot.finish) slot.finish();
      slot.classList.remove('has-attempt');
      slot.querySelector('button').setAttribute('aria-pressed', String(reveal));
    });
    eye.setAttribute('aria-label', reveal ? '遮蔽全部答案' : '显示全部答案');
    eye.title = reveal ? '遮蔽全部答案' : '显示全部答案';
  });
})();
