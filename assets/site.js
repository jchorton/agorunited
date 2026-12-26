// The site works without this file. It adds two conveniences: the copy buttons,
// and choosing the problem on the form when you arrive from a problem's page.
for (const button of document.querySelectorAll('.copy')) {
  const label = button.textContent;
  button.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(document.getElementById(button.dataset.target).textContent);
      button.textContent = 'Copied';
      setTimeout(() => { button.textContent = label; }, 2000);
    } catch (e) { button.textContent = 'Select it and copy'; }
  });
}

const problem = document.querySelector('.intake select[name=problem]');
const wanted = new URLSearchParams(location.search).get('problem');
if (problem && [...problem.options].some((option) => option.value === wanted)) problem.value = wanted;
