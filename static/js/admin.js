const venueSelect = document.getElementById('event-venue');
const rangesElement = document.getElementById('venue-price-ranges');
const backRange = document.getElementById('price-range-back');
const middleRange = document.getElementById('price-range-middle');
const frontRange = document.getElementById('price-range-front');

if (!venueSelect || !rangesElement || !backRange || !middleRange || !frontRange) {
    throw new Error('Missing venue price range controls.');
}

const venuePriceRanges = JSON.parse(rangesElement.textContent);

function updatePriceRanges() {
    const ranges = venuePriceRanges[venueSelect.value];
    if (!ranges) {
        throw new Error(`No price ranges configured for ${venueSelect.value}.`);
    }

    backRange.textContent = ranges.back;
    middleRange.textContent = ranges.middle;
    frontRange.textContent = ranges.front;
}

venueSelect.addEventListener('change', updatePriceRanges);
