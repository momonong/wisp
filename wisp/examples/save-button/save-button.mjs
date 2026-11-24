export function bindSave(button, save, report) {
  button.addEventListener('click', async () => {
    try {
      await save();
      report('已儲存');
    } catch {
      report('儲存失敗');
    }
  });
}
