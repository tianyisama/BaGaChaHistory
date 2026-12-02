function initialSize(area) {
  const maxWidth = Math.max(320, area.width - 32);
  const maxHeight = Math.max(360, area.height - 32);
  return {
    width: Math.min(maxWidth, Math.max(Math.min(640, maxWidth), Math.min(820, Math.round(area.width * 0.58)))),
    height: Math.min(maxHeight, Math.max(Math.min(520, maxHeight), Math.min(660, Math.round(area.height * 0.76))))
  };
}
module.exports = {initialSize};
