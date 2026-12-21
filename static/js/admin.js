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

document.querySelectorAll('.seat-map').forEach((seatMap) => {
    const selection = seatMap.parentElement.querySelector('[data-seat-selection]');
    const releaseForm = seatMap.parentElement.querySelector('[data-seat-release-form]');
    const releaseButton = releaseForm?.querySelector('[data-seat-release-button]');
    const assignForm = seatMap.parentElement.querySelector('[data-seat-assign-form]');
    const assignButton = assignForm?.querySelector('[data-seat-assign-button]');
    const assignSeatId = assignForm?.querySelector('[data-seat-assign-id]');
    const ticketIssued = seatMap.parentElement.querySelector('[data-seat-ticket-issued]');
    const ticketCodeOutput = ticketIssued?.querySelector('[data-seat-ticket-code]');
    const ticketEmailStatus = ticketIssued?.querySelector('[data-seat-ticket-email-status]');
    const ticketQr = ticketIssued?.querySelector('[data-seat-ticket-qr]');
    const ticketLink = ticketIssued?.querySelector('[data-seat-ticket-link]');
    const discountForm = seatMap.parentElement.querySelector('[data-seat-discount-form]');
    const discountButton = discountForm?.querySelector('[data-seat-discount-button]');
    const discountToggle = seatMap.parentElement.querySelector('[data-seat-discount-toggle]');
    const discountResult = discountForm?.querySelector('[data-seat-discount-result]');
    const eventDiscountNote = seatMap.closest('.event-row')
        ?.querySelector('[data-event-discount-note]');
    if (
        !selection || !releaseForm || !releaseButton || !assignForm
        || !assignButton || !assignSeatId || !ticketIssued || !ticketCodeOutput
        || !ticketEmailStatus
        || !ticketQr || !ticketLink || !discountForm || !discountButton || !discountToggle
        || !discountResult || !eventDiscountNote
    ) {
        throw new Error('Missing seat selection controls.');
    }

    let selectedSeat = null;

    function updateSeatSelection(seat) {
        const isBooked = seat.dataset.booked === 'true';
        const isReserved = seat.dataset.reserved === 'true';
        const status = isBooked ? 'Занято' : isReserved ? 'Временная бронь' : 'Свободно';
        const buyer = seat.dataset.buyerName;
        const buyerInfo = isBooked
            ? ` Покупатель: ${buyer || 'не указан'}.`
            : isReserved ? ' Место временно зарезервировано.' : ' Покупателя нет.';
        const discountPercent = Number(seat.dataset.discountPercent || 0);
        const discountInfo = discountPercent ? ` Скидка: ${discountPercent}%.` : '';
        selection.textContent =
            `Ряд ${seat.dataset.row}, место ${seat.dataset.seat} — ${status}. ` +
            `Цена: ${seat.dataset.price} сомони.${discountInfo}${buyerInfo}`;
    }

    seatMap.addEventListener('click', (event) => {
        const seat = event.target instanceof Element
            ? event.target.closest('.seat-cell')
            : null;
        if (!seat || !seatMap.contains(seat)) return;

        seatMap.querySelectorAll('.seat-cell').forEach((seatButton) => {
            seatButton.setAttribute('aria-pressed', String(seatButton === seat));
        });

        selectedSeat = seat;
        const isBooked = seat.dataset.booked === 'true';
        const isReserved = seat.dataset.reserved === 'true';
        releaseForm.hidden = !isBooked;
        releaseButton.disabled = !isBooked;
        assignButton.disabled = isBooked || isReserved;
        if (isBooked) {
            releaseForm.action = seat.dataset.releaseUrl;
            releaseForm.dataset.row = seat.dataset.row;
            releaseForm.dataset.seat = seat.dataset.seat;
        }
        assignForm.hidden = isBooked || isReserved;
        discountForm.hidden = true;
        discountToggle.setAttribute('aria-expanded', 'false');
        assignSeatId.value = seat.dataset.seatId;
        ticketIssued.hidden = true;
        updateSeatSelection(seat);
    });

    discountToggle.addEventListener('click', () => {
        const opening = discountForm.hidden;
        discountForm.hidden = !opening;
        assignForm.hidden = true;
        releaseForm.hidden = true;
        ticketIssued.hidden = true;
        discountToggle.setAttribute('aria-expanded', String(opening));
    });

    assignForm.addEventListener('submit', async (event) => {
        event.preventDefault();
        assignButton.disabled = true;
        try {
            const response = await fetch(assignForm.action, {
                method: 'POST',
                headers: {
                    'Accept': 'application/json',
                    'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8',
                },
                body: new URLSearchParams(new FormData(assignForm)),
            });
            const contentType = response.headers.get('content-type') || '';
            if (!contentType.includes('application/json')) {
                throw new Error('Сервер вернул неожиданный ответ. Обновите страницу.');
            }
            const ticket = await response.json();
            if (!response.ok) throw new Error(ticket.error || 'Не удалось занять место.');

            ticketCodeOutput.textContent = ticket.ticket_code;
            ticketEmailStatus.textContent = ticket.email_sent
                ? `QR-билет отправлен на ${ticket.buyer_email}.`
                : `Билет создан, но письмо на ${ticket.buyer_email} отправить не удалось.`;
            ticketQr.src = ticket.qr_url;
            ticketLink.href = ticket.ticket_url;
            ticketIssued.hidden = false;
            assignForm.hidden = true;
            releaseForm.action = selectedSeat.dataset.releaseUrl;
            releaseForm.dataset.row = selectedSeat.dataset.row;
            releaseForm.dataset.seat = selectedSeat.dataset.seat;
            releaseForm.hidden = false;
            releaseButton.disabled = false;
            selectedSeat.dataset.booked = 'true';
            selectedSeat.dataset.buyerName = ticket.buyer_name;
            selectedSeat.dataset.price = String(ticket.price);
            selectedSeat.dataset.discountPercent = '0';
            selectedSeat.dataset.reserved = 'false';
            selectedSeat.classList.remove('seat-cell--free', 'seat-cell--price-colored');
            selectedSeat.classList.add('seat-cell--booked');
            selectedSeat.setAttribute(
                'aria-label',
                `Ряд ${ticket.row_num}, место ${ticket.seat_num} — занято, ${ticket.price} сомони`,
            );
            updateSeatSelection(selectedSeat);
        } catch (error) {
            selection.textContent = error.message || 'Не удалось занять место.';
        } finally {
            assignButton.disabled = false;
        }
    });

    releaseForm.addEventListener('submit', (event) => {
        const row = releaseForm.dataset.row;
        const seat = releaseForm.dataset.seat;
        if (!window.confirm(
            `Освободить место ${row}-${seat}? Убедитесь, что возврат билета уже оформлен.`,
        )) {
            event.preventDefault();
        }
    });

    discountForm.addEventListener('submit', async (event) => {
        event.preventDefault();
        const discountPercent = Number(discountForm.elements.discount_percent.value);
        if (!window.confirm(
            `Установить скидку ${discountPercent}% на все свободные места этого мероприятия? ` +
            'Цена уже купленных билетов не изменится.',
        )) {
            return;
        }
        discountButton.disabled = true;
        discountResult.textContent = '';
        try {
            const response = await fetch(discountForm.action, {
                method: 'POST',
                headers: {
                    'Accept': 'application/json',
                    'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8',
                },
                body: new URLSearchParams(new FormData(discountForm)),
            });
            const contentType = response.headers.get('content-type') || '';
            if (!contentType.includes('application/json')) {
                throw new Error('Сервер вернул неожиданный ответ. Обновите страницу.');
            }
            const discount = await response.json();
            if (!response.ok) throw new Error(discount.error || 'Не удалось применить скидку.');

            discountResult.textContent = discount.message;
            eventDiscountNote.textContent = discount.discount_percent
                ? `Скидка ${discount.discount_percent}% на свободные места`
                : 'Скидки на места нет';
            seatMap.querySelectorAll('.seat-cell').forEach((seat) => {
                if (
                    seat.dataset.booked === 'true'
                    || seat.dataset.reserved === 'true'
                ) return;
                const basePrice = Number(seat.dataset.basePrice);
                const price = Math.floor(
                    (basePrice * (100 - discount.discount_percent) + 50) / 100,
                );
                seat.dataset.discountPercent = String(discount.discount_percent);
                seat.dataset.price = String(price);
                seat.setAttribute(
                    'aria-label',
                    `Ряд ${seat.dataset.row}, место ${seat.dataset.seat} — свободно, ` +
                    `${price} сомони${discount.discount_percent ? `, скидка ${discount.discount_percent}%` : ''}`,
                );
            });
            if (selectedSeat) updateSeatSelection(selectedSeat);
        } catch (error) {
            discountResult.textContent = error.message || 'Не удалось применить скидку.';
        } finally {
            discountButton.disabled = false;
        }
    });
});

document.querySelectorAll('[data-ticket-check]').forEach((ticketCheck) => {
    const form = ticketCheck.querySelector('[data-ticket-check-form]');
    const codeInput = ticketCheck.querySelector('[name="ticket_code"]');
    const result = ticketCheck.querySelector('[data-ticket-check-result]');
    const cameraToggle = ticketCheck.querySelector('[data-ticket-camera-toggle]');
    const cameraVideo = ticketCheck.querySelector('[data-ticket-camera]');
    const ticketHistory = ticketCheck.querySelector('[data-ticket-check-history]');
    const ticketList = ticketCheck.querySelector('[data-ticket-check-list]');
    const ticketCount = ticketCheck.querySelector('[data-ticket-check-count]');
    const ticketEmpty = ticketCheck.querySelector('[data-ticket-check-empty]');
    if (
        !form || !codeInput || !result || !cameraToggle || !cameraVideo
        || !form.dataset.undoAction || !ticketHistory || !ticketList || !ticketCount || !ticketEmpty
    ) {
        throw new Error('Missing ticket check controls.');
    }

    function showResult(message, status) {
        result.textContent = message;
        result.className = `ticket-check__result ticket-check__result--${status}`;
    }

    function updateTicketHistoryCount() {
        ticketCount.textContent = String(ticketList.children.length);
        ticketEmpty.hidden = ticketList.children.length > 0;
    }

    async function undoTicketCheckIn(ticketCode, item, button) {
        if (!window.confirm(
            `Отменить отметку о входе билета ${ticketCode}? Его можно будет проверить повторно.`,
        )) {
            return;
        }

        const csrfToken = form.querySelector('[name="csrf_token"]');
        if (!csrfToken) throw new Error('Missing CSRF token for ticket check-in.');
        button.disabled = true;
        try {
            const response = await fetch(form.dataset.undoAction, {
                method: 'POST',
                headers: {
                    'Accept': 'application/json',
                    'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8',
                },
                body: new URLSearchParams({
                    csrf_token: csrfToken.value,
                    ticket_code: ticketCode,
                }),
            });
            const contentType = response.headers.get('content-type') || '';
            if (!contentType.includes('application/json')) {
                throw new Error('Сервер вернул неожиданный ответ. Обновите страницу.');
            }
            const undoResult = await response.json();
            if (!response.ok) throw new Error(undoResult.error || 'Не удалось отменить отметку.');
            item.remove();
            updateTicketHistoryCount();
            showResult(undoResult.message, 'valid');
        } catch (error) {
            button.disabled = false;
            showResult(error.message || 'Не удалось отменить отметку.', 'error');
        }
    }

    function getTicketIdentifier(value) {
        const rawValue = value.trim();
        try {
            const url = new URL(rawValue);
            const match = url.pathname.match(/\/ticket\/([^/]+)\/?$/);
            if (match) return decodeURIComponent(match[1]);
        } catch {
            return rawValue;
        }
        return rawValue;
    }

    function addCheckedTicket(ticket) {
        const alreadyListed = Array.from(ticketList.children).some(
            (item) => item.dataset.ticketCode === ticket.ticket_code,
        );
        if (alreadyListed) return;

        const item = document.createElement('li');
        item.dataset.ticketCode = ticket.ticket_code;
        const description = document.createElement('span');
        description.textContent =
            `${ticket.ticket_code} · ${ticket.buyer_name} · ` +
            `ряд ${ticket.row_num}, место ${ticket.seat_num}`;
        const checkedAt = document.createElement('time');
        checkedAt.dateTime = `${ticket.checked_in_at.replace(' ', 'T')}Z`;
        checkedAt.textContent = new Date(checkedAt.dateTime).toLocaleString('ru-RU');
        const undoButton = document.createElement('button');
        undoButton.className = 'ticket-check__undo';
        undoButton.type = 'button';
        undoButton.dataset.ticketUndo = '';
        undoButton.setAttribute(
            'aria-label',
            `Отменить отметку о входе билета ${ticket.ticket_code}`,
        );
        undoButton.title = 'Отменить отметку о входе';
        undoButton.textContent = '×';
        undoButton.addEventListener(
            'click',
            () => undoTicketCheckIn(ticket.ticket_code, item, undoButton),
        );
        item.append(description, checkedAt, undoButton);
        ticketList.prepend(item);
        updateTicketHistoryCount();
    }

    ticketList.querySelectorAll('[data-ticket-undo]').forEach((button) => {
        const item = button.closest('[data-ticket-code]');
        if (!item) throw new Error('Missing checked ticket list item.');
        button.addEventListener(
            'click',
            () => undoTicketCheckIn(item.dataset.ticketCode, item, button),
        );
    });

    async function checkTicket() {
        codeInput.value = getTicketIdentifier(codeInput.value);
        if (!codeInput.value) return;

        const submitButton = form.querySelector('button[type="submit"]');
        if (!submitButton) throw new Error('Missing ticket check submit button.');
        submitButton.disabled = true;
        showResult('Проверяем билет…', 'pending');
        try {
            const response = await fetch(form.action, {
                method: 'POST',
                headers: {
                    'Accept': 'application/json',
                    'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8',
                },
                body: new URLSearchParams(new FormData(form)),
            });
            const contentType = response.headers.get('content-type') || '';
            if (!contentType.includes('application/json')) {
                if (response.redirected || /\/admin\/login(?:\?|$)/.test(response.url)) {
                    throw new Error('Сеанс админ-панели завершён. Обновите страницу и войдите снова.');
                }
                throw new Error('Сервер вернул страницу вместо результата проверки. Обновите страницу и попробуйте снова.');
            }
            const checkResult = await response.json();
            if (!response.ok) throw new Error(checkResult.error || 'Не удалось проверить билет.');
            showResult(checkResult.message, checkResult.status);
            if (checkResult.ticket) {
                result.textContent +=
                    ` ${checkResult.ticket.event_title} — ряд ${checkResult.ticket.row_num}, место ${checkResult.ticket.seat_num}.`;
                if (checkResult.status === 'valid') {
                    addCheckedTicket(checkResult.ticket);
                }
            }
        } catch (error) {
            showResult(error.message || 'Ошибка при проверке билета.', 'error');
        } finally {
            submitButton.disabled = false;
        }
    }

    form.addEventListener('submit', (event) => {
        event.preventDefault();
        checkTicket();
    });

    let cameraStream = null;
    let cameraActive = false;

    function stopTicketCamera() {
        cameraActive = false;
        if (cameraStream) {
            cameraStream.getTracks().forEach((track) => track.stop());
            cameraStream = null;
        }
        cameraVideo.srcObject = null;
        cameraVideo.hidden = true;
        ticketHistory.hidden = false;
        cameraToggle.textContent = 'Включить камеру';
    }

    let qrDetector = null;
    if ('BarcodeDetector' in window) {
        try {
            qrDetector = new BarcodeDetector({ formats: ['qr_code'] });
        } catch (error) {
            console.warn('Native QR scanner is unavailable; using the local QR decoder.', error);
        }
    }
    const qrFallback = typeof window.jsQR === 'function' ? window.jsQR : null;
    let qrCanvas = null;
    let qrCanvasContext = null;

    if (!navigator.mediaDevices?.getUserMedia) {
        cameraToggle.disabled = true;
        showResult('Доступ к камере не поддерживается этим браузером или страницей.', 'error');
    } else {
        if (!qrDetector && !qrFallback) {
            cameraToggle.disabled = true;
            showResult('Не удалось загрузить QR-сканер. Обновите страницу и попробуйте снова.', 'error');
        }
        cameraToggle.addEventListener('click', async () => {
            if (cameraActive) {
                stopTicketCamera();
                return;
            }
            try {
                cameraStream = await navigator.mediaDevices.getUserMedia({
                    video: { facingMode: { ideal: 'environment' } },
                });
                cameraVideo.srcObject = cameraStream;
                ticketHistory.hidden = true;
                cameraVideo.hidden = false;
                await cameraVideo.play();
                cameraActive = true;
                cameraToggle.textContent = 'Выключить камеру';
                showResult('Наведите камеру на QR-код.', 'pending');

                const scanFrame = async () => {
                    if (!cameraActive) return;
                    try {
                        let rawValue = null;
                        if (qrDetector) {
                            const codes = await qrDetector.detect(cameraVideo);
                            rawValue = codes.length ? codes[0].rawValue : null;
                        } else if (qrFallback && cameraVideo.videoWidth) {
                            const maxWidth = 640;
                            const scale = Math.min(1, maxWidth / cameraVideo.videoWidth);
                            const width = Math.round(cameraVideo.videoWidth * scale);
                            const height = Math.round(cameraVideo.videoHeight * scale);
                            if (!qrCanvas) {
                                qrCanvas = document.createElement('canvas');
                                qrCanvasContext = qrCanvas.getContext(
                                    '2d',
                                    { willReadFrequently: true },
                                );
                            }
                            if (!qrCanvasContext) {
                                throw new Error('Не удалось обработать кадр камеры.');
                            }
                            qrCanvas.width = width;
                            qrCanvas.height = height;
                            qrCanvasContext.drawImage(cameraVideo, 0, 0, width, height);
                            const frame = qrCanvasContext.getImageData(0, 0, width, height);
                            const code = qrFallback(
                                frame.data,
                                frame.width,
                                frame.height,
                                { inversionAttempts: 'dontInvert' },
                            );
                            rawValue = code ? code.data : null;
                        }
                        if (rawValue) {
                            codeInput.value = rawValue;
                            stopTicketCamera();
                            await checkTicket();
                            return;
                        }
                    } catch (error) {
                        stopTicketCamera();
                        showResult(error.message || 'Не удалось прочитать QR-код.', 'error');
                        return;
                    }
                    if (cameraActive) window.setTimeout(scanFrame, 250);
                };
                scanFrame();
            } catch (error) {
                stopTicketCamera();
                showResult(error.message || 'Не удалось включить камеру.', 'error');
            }
        });
        window.addEventListener('pagehide', stopTicketCamera);
    }
});
