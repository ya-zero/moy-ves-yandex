const grid = document.querySelector('.grid');
let saving = false;
document.documentElement.classList.add('with-js');

function cancel(editor) {
    const form = editor.querySelector('form');
    if (form.getAttribute('aria-busy') === 'true') return;
    form.reset();
    form.querySelector('[data-date]').setAttribute('aria-expanded', 'false');
    form.querySelector('[data-error]').hidden = true;
    editor.open = false;
    editor.querySelector('summary').focus({preventScroll: true});
}

grid.addEventListener('toggle', event => {
    const editor = event.target;
    if (!editor.matches('.week-editor') || !editor.open) return;
    const weight = editor.querySelector('[name="weight"]');
    weight.focus({preventScroll: true});
    weight.select();
}, true);

grid.addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button) return;
    if (button.matches('[data-cancel]')) cancel(button.closest('.week-editor'));
    if (button.matches('[data-date]')) {
        const expanded = button.getAttribute('aria-expanded') === 'true';
        button.setAttribute('aria-expanded', String(!expanded));
        if (!expanded) button.form.elements.date.focus({preventScroll: true});
    }
});

grid.addEventListener('keydown', event => {
    const editor = event.target.closest('.week-editor[open]');
    if (editor && event.key === 'Escape') {
        event.preventDefault();
        cancel(editor);
    }
});

grid.addEventListener('submit', async event => {
    event.preventDefault();
    const form = event.target;
    const error = form.querySelector('[data-error]');
    if (saving) {
        error.textContent = 'Дождитесь сохранения другого замера.';
        error.hidden = false;
        return;
    }
    const card = form.closest('.card');
    const save = form.querySelector('.save');
    saving = true;
    save.disabled = true;
    form.setAttribute('aria-busy', 'true');
    error.hidden = true;
    try {
        const response = await fetch(form.action, {method: 'POST', body: new FormData(form)});
        const page = new DOMParser().parseFromString(await response.text(), 'text/html');
        if (response.status === 422) {
            error.textContent = page.querySelector('#' + card.id + ' [data-error]').textContent;
            error.hidden = false;
            return;
        }
        const updatedCard = page.getElementById(card.id);
        const overview = page.getElementById('overview');
        if (!response.ok || !updatedCard || !overview) {
            throw new Error('Не удалось сохранить замер. Обновите страницу и попробуйте снова.');
        }
        const nextCard = card.nextElementSibling;
        if (nextCard) {
            nextCard.querySelector('[data-delta]').replaceWith(
                page.getElementById(nextCard.id).querySelector('[data-delta]')
            );
        }
        document.getElementById('overview').replaceWith(overview);
        card.replaceWith(updatedCard);
        updatedCard.querySelector('summary').focus({preventScroll: true});
    } catch (failure) {
        error.textContent = failure instanceof TypeError
            ? 'Не удалось связаться с сервером. Проверьте соединение и повторите попытку.'
            : failure.message;
        error.hidden = false;
    } finally {
        saving = false;
        save.disabled = false;
        form.removeAttribute('aria-busy');
    }
});
