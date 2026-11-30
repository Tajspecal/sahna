export function createEventScene({ THREE, OrbitControls, EVENT, SEATS, ui, showFatalError }) {
    let renderer;
    try {
        renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' });
    } catch (error) {
        showFatalError('Ваш браузер не поддерживает WebGL. Откройте страницу в современном браузере или включите аппаратное ускорение.');
        throw error;
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.75));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.08;
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    ui.hall.prepend(renderer.domElement);
    const canvas = renderer.domElement;

    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0x10090a);
    scene.fog = new THREE.Fog(0x10090a, 52, 118);

    const camera = new THREE.PerspectiveCamera(40, 1, 0.5, 300);

    const controls = new OrbitControls(camera, canvas);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;

    const STAGE_TOP = 1.0;
    const ROOM_WIDTH = EVENT.roomWidth || 26;
    const STAGE_WIDTH = EVENT.stageWidth || 22;
    const SCREEN = {
        width: Math.min(25, STAGE_WIDTH * 0.7),
        height: 8,
        y: 5.2,
        z: -7.3,
    };

    /* ------------------------------------------------------------------ */
    /*  Вспомогательные функции                                            */
    /* ------------------------------------------------------------------ */
    function standard(color, extra = {}) {
        return new THREE.MeshStandardMaterial({ color, roughness: 0.75, metalness: 0.05, ...extra });
    }

    function basic(color, extra = {}) {
        return new THREE.MeshBasicMaterial({ color, ...extra });
    }

    function addMesh(geometry, material, x, y, z, parent = scene) {
        const mesh = new THREE.Mesh(geometry, material);
        mesh.position.set(x, y, z);
        mesh.castShadow = true;
        mesh.receiveShadow = true;
        parent.add(mesh);
        return mesh;
    }

    function addBox(width, height, depth, material, x, y, z, parent = scene) {
        return addMesh(new THREE.BoxGeometry(width, height, depth), material, x, y, z, parent);
    }

    function canvasTexture(width, height, draw) {
        const element = document.createElement('canvas');
        element.width = width;
        element.height = height;
        draw(element.getContext('2d'), width, height);
        const texture = new THREE.CanvasTexture(element);
        texture.colorSpace = THREE.SRGBColorSpace;
        texture.anisotropy = renderer.capabilities.getMaxAnisotropy();
        return texture;
    }

    // Мягкое свечение вокруг ламп: все точки одного цвета рисуются за один проход
    const glowTexture = canvasTexture(128, 128, (ctx, w, h) => {
        const glow = ctx.createRadialGradient(w / 2, h / 2, 0, w / 2, h / 2, w / 2);
        glow.addColorStop(0, 'rgba(255, 255, 255, 1)');
        glow.addColorStop(0.25, 'rgba(255, 255, 255, 0.55)');
        glow.addColorStop(1, 'rgba(255, 255, 255, 0)');
        ctx.fillStyle = glow;
        ctx.fillRect(0, 0, w, h);
    });

    function addGlows(points, color, size, parent = scene) {
        const geometry = new THREE.BufferGeometry().setFromPoints(points);
        const material = new THREE.PointsMaterial({
            map: glowTexture,
            color,
            size,
            transparent: true,
            blending: THREE.AdditiveBlending,
            depthWrite: false,
        });
        parent.add(new THREE.Points(geometry, material));
    }

    const point = (x, y, z) => new THREE.Vector3(x, y, z);

    /* ------------------------------------------------------------------ */
    /*  Свет, пол и стены                                                  */
    /* ------------------------------------------------------------------ */
    scene.add(new THREE.HemisphereLight(0xffe6d2, 0x211013, 1.15));
    const keyLight = new THREE.DirectionalLight(0xffdfc5, 2.1);
    keyLight.position.set(-7, 24, 16);
    keyLight.castShadow = true;
    keyLight.shadow.mapSize.set(1536, 1536);
    keyLight.shadow.camera.left = -25;
    keyLight.shadow.camera.right = 25;
    keyLight.shadow.camera.top = 20;
    keyLight.shadow.camera.bottom = -12;
    keyLight.shadow.camera.near = 1;
    keyLight.shadow.camera.far = 75;
    keyLight.shadow.bias = -0.00012;
    keyLight.shadow.normalBias = 0.035;
    scene.add(keyLight);

    [
        { color: 0xffbd78, intensity: 13, position: [0, 4.5, -4.5] },
        { color: 0xc8443d, intensity: 8, position: [-8, 5, -2] },
        { color: 0xc8443d, intensity: 8, position: [8, 5, -2] },
    ].forEach(({ color, intensity, position }) => {
        const light = new THREE.PointLight(color, intensity, 22, 1.5);
        light.position.set(...position);
        scene.add(light);
    });

    const carpetTexture = canvasTexture(512, 512, (ctx, w, h) => {
        ctx.fillStyle = '#292021';
        ctx.fillRect(0, 0, w, h);
        for (let y = 0; y < h; y += 4) {
            ctx.fillStyle = y % 8 === 0 ? 'rgba(190, 133, 99, .075)' : 'rgba(0, 0, 0, .09)';
            ctx.fillRect(0, y, w, 1);
        }
        for (let x = 0; x < w; x += 8) {
            ctx.fillStyle = 'rgba(228, 185, 143, .035)';
            ctx.fillRect(x, 0, 1, h);
        }
    });

    carpetTexture.wrapS = THREE.RepeatWrapping;
    carpetTexture.wrapT = THREE.RepeatWrapping;
    carpetTexture.repeat.set(3, 5);
    const floor = addMesh(
        new THREE.PlaneGeometry(ROOM_WIDTH, 40),
        standard(0xffffff, { map: carpetTexture, roughness: 0.96 }),
        0, -0.01, 10,
    );
    floor.rotation.x = -Math.PI / 2;
    addMesh(new THREE.PlaneGeometry(ROOM_WIDTH, 14), standard(0x090708, { roughness: 1 }), 0, 6.5, -8.25);

    const wallMaterial = standard(0x3e141a, { roughness: 0.92 });
    const trimMaterial = standard(0x72523c, { metalness: 0.55, roughness: 0.42 });
    const sconces = [];
    for (const side of [-1, 1]) {
        // Плоскость видна только изнутри, поэтому не мешает при вращении камеры
        const wallX = side * ROOM_WIDTH / 2;
        const trimX = side * (ROOM_WIDTH / 2 - 0.18);
        const wall = addMesh(new THREE.PlaneGeometry(37, 13), wallMaterial, wallX, 6.5, 10);
        wall.rotation.y = -side * Math.PI / 2;
        addBox(0.16, 0.16, 36, trimMaterial, trimX, 12.35, 10);
        addBox(0.1, 0.1, 36, trimMaterial, trimX, 0.55, 10);
        for (const z of [1, 8, 15, 22]) {
            addBox(0.16, 11.7, 0.34, trimMaterial, trimX, 6.5, z);
            addBox(0.14, 8.2, 0.12, standard(0x56212a, { roughness: 0.88 }), side * (ROOM_WIDTH / 2 - 0.3), 6.55, z);
        }
        for (let z = 3; z <= 25; z += 5.5) {
            sconces.push(point(side * (ROOM_WIDTH / 2 - 0.15), 4.2 + z * 0.17, z));
        }
    }
    addGlows(sconces, 0xd8874b, 0.65);
    for (const side of [-1, 1]) {
        for (let z = 3; z <= 25; z += 5.5) {
            addBox(0.2, 0.42, 0.12, standard(0x9a6a43, { metalness: 0.48, roughness: 0.38 }), side * (ROOM_WIDTH / 2 - 0.28), 4.2 + z * 0.17, z);
        }
    }

    const acousticMaterial = standard(0x271519, { roughness: 0.94 });
    const acousticTrim = standard(0x795b43, { metalness: 0.48, roughness: 0.43 });
    for (const side of [-1, 1]) {
        addBox(4.5, 7.3, 0.18, acousticMaterial, side * 10.1, 5.7, -8.02);
        for (const xOffset of [-1.65, -0.55, 0.55, 1.65]) {
            addBox(0.055, 7, 0.08, acousticTrim, side * 10.1 + xOffset, 5.7, -7.9);
        }
    }
    for (const x of [-10.2, -6.8, -3.4, 0, 3.4, 6.8, 10.2]) {
        addBox(3.1, 2.15, 0.16, acousticMaterial, x, 12.05, -8.02);
        addBox(3.1, 0.045, 0.06, acousticTrim, x, 10.98, -7.9);
    }

    /* ------------------------------------------------------------------ */
    /*  Подиум сцены                                                       */
    /* ------------------------------------------------------------------ */
    addBox(STAGE_WIDTH, STAGE_TOP, 8.2, standard(0x241a1b, { roughness: 0.72 }), 0, STAGE_TOP / 2, -4.1);
    addBox(STAGE_WIDTH - 0.2, 0.03, 8, standard(0x795b43, { metalness: 0.18, roughness: 0.48 }), 0, STAGE_TOP + 0.015, -4.1);
    addBox(STAGE_WIDTH, 0.05, 0.07, standard(0xc49354, { metalness: 0.5, roughness: 0.38 }), 0, STAGE_TOP, 0);
    addBox(STAGE_WIDTH - 0.5, 0.1, 0.1, standard(0xd19a55, { emissive: 0x7d3d1d, emissiveIntensity: 0.8 }), 0, 0.2, 0.04);

    /* ------------------------------------------------------------------ */
    /*  Чёрный сценический занавес                                         */
    /* ------------------------------------------------------------------ */
    const screenTexture = canvasTexture(1024, 512, (ctx, w, h) => {
        ctx.fillStyle = '#16090c';
        ctx.fillRect(0, 0, w, h);
        for (let x = 0; x < w; x += 64) {
            const fold = ctx.createLinearGradient(x, 0, x + 64, 0);
            fold.addColorStop(0, 'rgba(0, 0, 0, .68)');
            fold.addColorStop(.24, 'rgba(112, 42, 44, .42)');
            fold.addColorStop(.5, 'rgba(43, 14, 19, .2)');
            fold.addColorStop(.78, 'rgba(112, 42, 44, .32)');
            fold.addColorStop(1, 'rgba(0, 0, 0, .72)');
            ctx.fillStyle = fold;
            ctx.fillRect(x, 0, 64, h);
        }
        const shade = ctx.createLinearGradient(0, 0, 0, h);
        shade.addColorStop(0, 'rgba(0, 0, 0, .38)');
        shade.addColorStop(.5, 'rgba(0, 0, 0, 0)');
        shade.addColorStop(1, 'rgba(0, 0, 0, .42)');
        ctx.fillStyle = shade;
        ctx.fillRect(0, 0, w, h);
        ctx.shadowColor = 'rgba(0, 0, 0, .85)';
        ctx.shadowBlur = 12;
        ctx.fillStyle = '#e6bf82';
        ctx.font = '700 96px Georgia, serif';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText('SAHNA', w / 2, h / 2);
    });
    const screenMaterial = new THREE.MeshBasicMaterial({ map: screenTexture, toneMapped: false });
    addMesh(
        new THREE.BoxGeometry(SCREEN.width + 0.32, SCREEN.height + 0.32, 0.2),
        standard(0x151719, { metalness: 0.55, roughness: 0.42 }),
        0, SCREEN.y, SCREEN.z - 0.13,
    );
    addMesh(
        new THREE.PlaneGeometry(SCREEN.width, SCREEN.height),
        screenMaterial,
        0, SCREEN.y, SCREEN.z,
    );
    const screenTrim = standard(0xa47b4c, { metalness: 0.52, roughness: 0.38, emissive: 0x29170b, emissiveIntensity: 0.3 });
    addBox(0.09, SCREEN.height + 0.12, 0.08, screenTrim, -SCREEN.width / 2 - 0.045, SCREEN.y, SCREEN.z + 0.08);
    addBox(0.09, SCREEN.height + 0.12, 0.08, screenTrim, SCREEN.width / 2 + 0.045, SCREEN.y, SCREEN.z + 0.08);
    addBox(SCREEN.width + 0.12, 0.09, 0.08, screenTrim, 0, SCREEN.y + SCREEN.height / 2 + 0.045, SCREEN.z + 0.08);
    addBox(SCREEN.width + 0.12, 0.09, 0.08, screenTrim, 0, SCREEN.y - SCREEN.height / 2 - 0.045, SCREEN.z + 0.08);
    {
        const stageRig = new THREE.Group();
        scene.add(stageRig);
        const metal = standard(0x806044, { metalness: 0.42, roughness: 0.46 });
        const darkMetal = standard(0x101619, { metalness: 0.5, roughness: 0.48 });
        const vertical = point(0, 1, 0);

        function addTrussBar(start, end, radius = 0.07) {
            const direction = end.clone().sub(start);
            const length = direction.length();
            const bar = addMesh(
                new THREE.CylinderGeometry(radius, radius, length, 8),
                metal,
                (start.x + end.x) / 2,
                (start.y + end.y) / 2,
                (start.z + end.z) / 2,
                stageRig,
            );
            bar.quaternion.setFromUnitVectors(vertical, direction.normalize());
        }

        const frontZ = -4.6;
        const rearZ = -6.7;
        const topY = 9.75;
        const trussHalfWidth = STAGE_WIDTH * 0.48;
        addTrussBar(point(-trussHalfWidth, topY, frontZ), point(trussHalfWidth, topY, frontZ), 0.12);
        addTrussBar(point(-trussHalfWidth, topY - 0.55, rearZ), point(trussHalfWidth, topY - 0.55, rearZ), 0.09);
        addTrussBar(point(-trussHalfWidth, topY, frontZ), point(-trussHalfWidth, topY - 0.55, rearZ), 0.07);
        addTrussBar(point(trussHalfWidth, topY, frontZ), point(trussHalfWidth, topY - 0.55, rearZ), 0.07);

        for (const side of [-1, 1]) {
            const innerX = side * STAGE_WIDTH * 0.38;
            const outerX = side * trussHalfWidth;
            addTrussBar(point(innerX, STAGE_TOP, frontZ), point(innerX, topY, frontZ), 0.09);
            addTrussBar(point(outerX, STAGE_TOP, frontZ), point(outerX, topY, frontZ), 0.09);
            for (let y = 1.6; y < topY - 1; y += 1.6) {
                const nextY = Math.min(y + 1.6, topY);
                addTrussBar(point(innerX, y, frontZ), point(outerX, nextY, frontZ), 0.045);
                addTrussBar(point(outerX, y, frontZ), point(innerX, nextY, frontZ), 0.045);
            }
        }

        const fixtureColors = [0xffc66c, 0xffe0ad, 0xfff0d2, 0xffc66c, 0xffe0ad, 0xfff0d2, 0xffc66c];
        fixtureColors.forEach((color, index) => {
            const fixtureSpan = STAGE_WIDTH * 0.76;
            const x = -fixtureSpan / 2 + (fixtureSpan / (fixtureColors.length - 1)) * index;
            addBox(0.56, 0.28, 0.48, darkMetal, x, 9.72, frontZ, stageRig);
            addMesh(
                new THREE.SphereGeometry(0.14, 12, 8),
                basic(color),
                x,
                9.49,
                frontZ + 0.12,
                stageRig,
            );
        });

        [
            { color: 0xffc078, intensity: 24, position: [-6.5, 5.5, -3.2] },
            { color: 0xffe0ad, intensity: 30, position: [0, 6.5, -4.5] },
            { color: 0xffc078, intensity: 24, position: [6.5, 5.5, -3.2] },
        ].forEach(({ color, intensity, position }) => {
            const light = new THREE.PointLight(color, intensity, 18, 1.5);
            light.position.set(...position);
            stageRig.add(light);
        });

        const sideScreenTexture = canvasTexture(512, 512, (ctx, w, h) => {
            ctx.fillStyle = '#16090c';
            ctx.fillRect(0, 0, w, h);
            const glow = ctx.createLinearGradient(0, 0, w, h);
            glow.addColorStop(0, '#2b1015');
            glow.addColorStop(0.5, '#8a4c31');
            glow.addColorStop(1, '#1b0b0e');
            ctx.fillStyle = glow;
            ctx.fillRect(55, 55, w - 110, h - 110);
            ctx.strokeStyle = 'rgba(232, 191, 130, .72)';
            ctx.lineWidth = 12;
            ctx.strokeRect(70, 70, w - 140, h - 140);
            ctx.beginPath();
            ctx.moveTo(90, h - 90);
            ctx.lineTo(w / 2, h / 2);
            ctx.lineTo(w - 90, 90);
            ctx.stroke();
        });
        for (const side of [-1, 1]) {
            const screenX = side * STAGE_WIDTH * 0.43;
            addBox(2.55, 2.9, 0.18, darkMetal, screenX, 5.2, -4.25, stageRig);
            const sideScreen = addMesh(
                new THREE.PlaneGeometry(2.32, 2.67),
                new THREE.MeshBasicMaterial({
                    map: sideScreenTexture,
                    toneMapped: false,
                    side: THREE.DoubleSide,
                }),
                screenX,
                5.2,
                -4.14,
                stageRig,
            );
            sideScreen.rotation.y = side * -0.12;
        }

        for (const side of [-1, 1]) {
            const x = side * STAGE_WIDTH * 0.45;
            addBox(1.05, 2.8, 0.9, darkMetal, x, 2.45, -1.45, stageRig);
            for (const y of [1.65, 2.45, 3.25]) {
                addMesh(
                    new THREE.CircleGeometry(0.2, 16),
                    basic(0x293238),
                    x,
                    y,
                    -1.02,
                    stageRig,
                );
            }
        }
    }

    /* ------------------------------------------------------------------ */
    /*  Портал сцены                                                       */
    /* ------------------------------------------------------------------ */
    const portalMaterial = standard(0x3a1115, { roughness: 0.95 });
    const portalHalfWidth = STAGE_WIDTH / 2 - 1.1;
    for (const side of [-1, 1]) {
        addBox(2.2, 11.5, 0.6, portalMaterial, side * portalHalfWidth, 5.75, -7.5);
    }
    addBox(STAGE_WIDTH, 1.2, 0.6, portalMaterial, 0, 10.9, -7.5);

    /* ------------------------------------------------------------------ */
    /*  Зрительный зал: ряды на ступенях и центральный проход              */
    /* ------------------------------------------------------------------ */
    const FIRST_ROW_Z = 3;
    const ROW_DEPTH = 1.15;
    const FIRST_HEIGHT = 0.15;
    const ROW_RISE = 0.24;      // каждый следующий ряд выше по оси Y
    const SEAT_SPACING = 0.9;
    const AISLE_WIDTH = 1.8;
    const WIDE_AISLE_WIDTH = 3.6;
    const CROSS_AISLE_DEPTH = ROW_DEPTH;
    const SPLIT_ROWS = EVENT.splitRows;
    const MAX_SEAT_ANGLE = 0.2;
    const EYE_HEIGHT = 1.2;     // высота глаз сидящего зрителя над ступенью

    const rowNumbers = [...new Set(SEATS.map((s) => s.row_num))].sort((a, b) => a - b);
    const rows = rowNumbers.map((number, index) => {
        const seats = SEATS.filter((s) => s.row_num === number).sort((a, b) => a.seat_num - b.seat_num);
        const leftCount = Math.ceil(seats.length / 2);
        const hasCenterAisle = SPLIT_ROWS === 0 || index < SPLIT_ROWS;
        const centerAisleWidth = hasCenterAisle
            ? (SPLIT_ROWS > 0 ? WIDE_AISLE_WIDTH : AISLE_WIDTH)
            : 0;
        const offsets = seats.map((_, i) => {
            if (!hasCenterAisle) return (i - (seats.length - 1) / 2) * SEAT_SPACING;
            return i < leftCount
                ? -(centerAisleWidth / 2 + (leftCount - i - 0.5) * SEAT_SPACING)
                : centerAisleWidth / 2 + (i - leftCount + 0.5) * SEAT_SPACING;
        });
        return {
            number,
            seats,
            offsets,
            halfWidth: Math.max(...offsets.map(Math.abs)),
            hasCenterAisle,
            centerAisleWidth,
            z: FIRST_ROW_Z + index * ROW_DEPTH
                + (SPLIT_ROWS > 0 && index >= SPLIT_ROWS ? CROSS_AISLE_DEPTH : 0),
            height: FIRST_HEIGHT + index * ROW_RISE,
        };
    });
    const hallHalfWidth = Math.max(...rows.map((r) => r.halfWidth)) + 1.4;

    function rowPoint(row, offset, y) {
        return point(offset, y, row.z);
    }

    const stepMeshes = [];
    const stepMaterial = standard(0x332729, { roughness: 0.95, map: carpetTexture });
    const carpetMaterial = standard(0x4a2d2e, { roughness: 0.92, map: carpetTexture });
    const aisleLight = basic(0x704b35);

    function buildStep(row) {
        if (row.hasCenterAisle) {
            const sectionWidth = hallHalfWidth - row.centerAisleWidth / 2;
            const sectionCenter = (hallHalfWidth + row.centerAisleWidth / 2) / 2;
            for (const side of [-1, 1]) {
                stepMeshes.push(addBox(
                    sectionWidth,
                    row.height,
                    ROW_DEPTH,
                    stepMaterial,
                    side * sectionCenter,
                    row.height / 2,
                    row.z,
                ));
            }
            addBox(
                row.centerAisleWidth - 0.25,
                0.02,
                ROW_DEPTH,
                carpetMaterial,
                0,
                row.height + 0.012,
                row.z,
            );
            addBox(
                row.centerAisleWidth - 0.25,
                0.03,
                0.045,
                aisleLight,
                0,
                row.height + 0.02,
                row.z - ROW_DEPTH / 2 + 0.03,
            );
        } else {
            stepMeshes.push(addBox(
                hallHalfWidth * 2,
                row.height,
                ROW_DEPTH,
                stepMaterial,
                0,
                row.height / 2,
                row.z,
            ));
        }
    }

    function buildRowLabels(row) {
        const texture = canvasTexture(128, 96, (ctx, w, h) => {
            ctx.fillStyle = 'rgba(14, 7, 8, 0.95)';
            ctx.fillRect(0, 0, w, h);
            ctx.fillStyle = '#d6a45e';
            ctx.font = '800 62px "Manrope", system-ui, sans-serif';
            ctx.textAlign = 'center';
            ctx.textBaseline = 'middle';
            ctx.fillText(String(row.number), w / 2, h / 2 + 3);
        });
        const material = new THREE.SpriteMaterial({ map: texture });
        for (const side of [-1, 1]) {
            const sprite = new THREE.Sprite(material);
            sprite.scale.set(0.72, 0.54, 1);
            sprite.position.copy(rowPoint(row, side * (row.halfWidth + 0.9), row.height + 0.5));
            scene.add(sprite);
        }
    }

    rows.forEach((row) => { buildStep(row); buildRowLabels(row); });
    if (SPLIT_ROWS > 0 && rows.length > SPLIT_ROWS) {
        const beforeAisle = rows[SPLIT_ROWS - 1];
        const afterAisle = rows[SPLIT_ROWS];
        addBox(
            hallHalfWidth * 2,
            0.02,
            CROSS_AISLE_DEPTH,
            carpetMaterial,
            0,
            beforeAisle.height + 0.012,
            (beforeAisle.z + afterAisle.z) / 2,
        );
    }
    // Дорожка между сценой и первым рядом
    addBox(
        rows[0].centerAisleWidth - 0.25,
        0.02,
        FIRST_ROW_Z - ROW_DEPTH / 2,
        carpetMaterial,
        0,
        0.012,
        (FIRST_ROW_Z - ROW_DEPTH / 2) / 2,
    );

    /* ------------------------------------------------------------------ */
    /*  Кресла (InstancedMesh: сотни кресел без потери скорости)           */
    /* ------------------------------------------------------------------ */
    const COLORS = { free: 0x91232b, hover: 0xd3544f, selected: 0xd6a45e, booked: 0x51474a };
    const PRICE_COLORS = { back: 0x43bd78, middle: 0x11a6d3, front: 0xd914ed };

    function roundedBackGeometry() {
        const w = 0.66;
        const h = 0.62;
        const r = 0.2;
        const shape = new THREE.Shape();
        shape.moveTo(-w / 2, -h / 2);
        shape.lineTo(w / 2, -h / 2);
        shape.lineTo(w / 2, h / 2 - r);
        shape.quadraticCurveTo(w / 2, h / 2, w / 2 - r, h / 2);
        shape.lineTo(-w / 2 + r, h / 2);
        shape.quadraticCurveTo(-w / 2, h / 2, -w / 2, h / 2 - r);
        shape.closePath();
        const geometry = new THREE.ExtrudeGeometry(shape, {
            depth: 0.1,
            bevelEnabled: true,
            bevelSize: 0.025,
            bevelThickness: 0.025,
            bevelSegments: 2,
            curveSegments: 6,
        });
        geometry.translate(0, 0, -0.05);
        return geometry;
    }

    const cushionGeometry = new THREE.BoxGeometry(0.68, 0.16, 0.54);
    const backGeometry = roundedBackGeometry();
    const armGeometry = new THREE.BoxGeometry(0.07, 0.24, 0.52);
    const baseGeometry = new THREE.BoxGeometry(0.52, 0.38, 0.1);

    const fabricTexture = canvasTexture(256, 256, (ctx, w, h) => {
        ctx.fillStyle = '#f1e8e2';
        ctx.fillRect(0, 0, w, h);
        for (let y = 0; y < h; y += 4) {
            ctx.fillStyle = y % 8 === 0 ? 'rgba(77, 42, 43, .07)' : 'rgba(255, 255, 255, .18)';
            ctx.fillRect(0, y, w, 1);
        }
        for (let x = 0; x < w; x += 4) {
            ctx.fillStyle = x % 8 === 0 ? 'rgba(58, 35, 36, .055)' : 'rgba(255, 255, 255, .12)';
            ctx.fillRect(x, 0, 1, h);
        }
    });
    const velvet = standard(0xffffff, { map: fabricTexture, roughness: 0.93 });
    const wood = standard(0x241719, { roughness: 0.5 });
    const armMetal = standard(0x806044, { metalness: 0.58, roughness: 0.4 });

    function seatPart(geometry, material, offset, tilt = 0) {
        const mesh = new THREE.InstancedMesh(geometry, material, SEATS.length);
        mesh.castShadow = true;
        mesh.receiveShadow = true;
        scene.add(mesh);
        return { mesh, offset, tilt };
    }
    const cushions = seatPart(cushionGeometry, velvet, [0, 0.45, 0]);
    const backs = seatPart(backGeometry, velvet, [0, 0.8, 0.31], 0.12);
    const seatParts = [
        cushions,
        backs,
        seatPart(armGeometry, armMetal, [-0.385, 0.53, 0.04]),
        seatPart(armGeometry, armMetal, [0.385, 0.53, 0.04]),
        seatPart(baseGeometry, wood, [0, 0.19, 0.1]),
    ];
    // Невидимые «коробки» вокруг кресел — по ним работает Raycaster
    const hitMesh = new THREE.InstancedMesh(new THREE.BoxGeometry(0.88, 0.95, 0.86), basic(0xffffff), SEATS.length);
    const allParts = [...seatParts, { mesh: hitMesh, offset: [0, 0.6, 0.06], tilt: 0 }];

    const seatObjects = [];
    const seatDummy = new THREE.Object3D();
    const partDummy = new THREE.Object3D();
    const matrix = new THREE.Matrix4();
    const paint = new THREE.Color();

    function paintSeat(seat) {
        let state = 'free';
        if (seat.data.is_booked === 1) state = 'booked';
        else if (seat.selected) state = 'selected';
        else if (seat.hovered) state = 'hover';
        const priceColor = EVENT.priceZonesColored && state === 'free'
            ? PRICE_COLORS[seat.data.price_tier]
            : null;
        if (EVENT.priceZonesColored && state === 'free' && priceColor === undefined) {
            throw new Error(`Unknown price tier: ${seat.data.price_tier}`);
        }
        seat.color = priceColor ?? COLORS[state];
        paint.setHex(seat.color);
        for (const { mesh } of [cushions, backs]) {
            mesh.setColorAt(seat.index, paint);
            mesh.instanceColor.needsUpdate = true;
        }
    }

    rows.forEach((row) => {
        row.seats.forEach((data, i) => {
            const index = seatObjects.length;
            const position = rowPoint(row, row.offsets[i], row.height);
            const angle = (row.offsets[i] / row.halfWidth) * MAX_SEAT_ANGLE;

            seatDummy.position.copy(position);
            seatDummy.rotation.y = angle;
            seatDummy.updateMatrix();
            for (const { mesh, offset, tilt } of allParts) {
                partDummy.position.set(...offset);
                partDummy.rotation.x = tilt;
                partDummy.updateMatrix();
                matrix.multiplyMatrices(seatDummy.matrix, partDummy.matrix);
                mesh.setMatrixAt(index, matrix);
            }

            const seat = { data, index, position, angle, selected: false, hovered: false };
            seatObjects.push(seat);
            paintSeat(seat);
        });
    });

    // Номера мест на сиденьях: одна текстура и один InstancedMesh на каждый номер
    const numberGeometry = new THREE.PlaneGeometry(0.34, 0.34);
    numberGeometry.rotateX(-Math.PI / 2);
    for (const seatNumber of new Set(SEATS.map((s) => s.seat_num))) {
        const group = seatObjects.filter((s) => s.data.seat_num === seatNumber);
        const texture = canvasTexture(128, 128, (ctx, w, h) => {
            ctx.fillStyle = '#ffffff';
            ctx.font = '800 84px "Manrope", system-ui, sans-serif';
            ctx.textAlign = 'center';
            ctx.textBaseline = 'middle';
            ctx.fillText(String(seatNumber), w / 2, h / 2 + 4);
        });
        const mesh = new THREE.InstancedMesh(
            numberGeometry,
            new THREE.MeshBasicMaterial({ map: texture, transparent: true, depthWrite: false }),
            group.length,
        );
        group.forEach((seat, i) => {
            seatDummy.position.copy(seat.position);
            seatDummy.rotation.y = seat.angle;
            seatDummy.updateMatrix();
            partDummy.position.set(0, 0.54, -0.12);
            partDummy.rotation.x = 0;
            partDummy.updateMatrix();
            matrix.multiplyMatrices(seatDummy.matrix, partDummy.matrix);
            mesh.setMatrixAt(i, matrix);
        });
        scene.add(mesh);
    }

    // Золотая подсветка выбранного кресла и кольцо-метка над ним
    const highlight = new THREE.Group();
    highlight.visible = false;
    highlight.scale.set(1.07, 1.07, 1.07);
    scene.add(highlight);
    const gold = standard(0xf59e0b, { emissive: 0xf59e0b, emissiveIntensity: 0.65 });
    addMesh(cushionGeometry, gold, 0, 0.42, 0, highlight);
    addMesh(backGeometry, gold, 0, 0.76, 0.3, highlight).rotation.x = 0.12;

    const marker = addMesh(new THREE.TorusGeometry(0.62, 0.065, 10, 40), basic(0xffc94d), 0, 0, 0);
    marker.rotation.x = Math.PI / 2;
    marker.visible = false;

    /* ------------------------------------------------------------------ */
    /*  Камера: свободный обзор из зала и вид с выбранного места            */
    /* ------------------------------------------------------------------ */

    return {
        renderer, canvas, scene, camera, controls, SCREEN, point, seatObjects,
        hitMesh, stepMeshes, paintSeat, highlight, marker, EYE_HEIGHT,
    };
}
