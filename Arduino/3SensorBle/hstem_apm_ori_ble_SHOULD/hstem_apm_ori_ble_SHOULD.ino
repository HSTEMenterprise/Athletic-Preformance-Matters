/*Author: Oliver, Sawyer
Date: 11/16/25
Last Updated: 11/19/26
Purpose: Getting the ESP32 to read data from the BN0O5 senor and transmit it via bluetooth to the UI
*/

#include <Adafruit_BNO055.h>
#include <NimBLEDevice.h>
#include <Preferences.h>
Preferences prefs;

Adafruit_BNO055 bno = Adafruit_BNO055(55);

// PCB Yellow and White wires: Shoulder
#define SERVICE_UUID "f06a5de9-5c7e-4b20-aef9-c120fb6711e4"
#define CHARACTERISTIC_UUID "f2181a7e-86de-4c6f-8d0d-1df47cadcd30"

// calibration and sample rate
#define FORCE_RECALIBRATE false   // set true for one flash to wipe the saved calibration
#define SAMPLE_MS 20              // 20 = 50 Hz, 10 = 100 Hz

NimBLEServer *server = nullptr;
NimBLECharacteristic *characteristic = nullptr;
bool device_connected = false;

class ServerCallbacks : public NimBLEServerCallbacks
{
  void onConnect(NimBLEServer *server, NimBLEConnInfo &connInfo) override
  {
    device_connected = true;
  }
  void onDisconnect(NimBLEServer *server, NimBLEConnInfo &connInfo, int reason) override
  {
    device_connected = false;
    ESP.restart();
  }
};

void setup()
{
  Serial.begin(9600); // Potentially set to 115200.
  Serial.println("INFO: Initializing.");

  /* Initialize BNO055. */
  if (!bno.begin())
  {
    Serial.println("ERROR: BNO055 sensor not detected. Halting.");
    while (1)
      ;
  }

  bno.setExtCrystalUse(true);

  // Calibration: restore from flash if we have it, otherwise calibrate once and save
  prefs.begin("bno055", false);
  adafruit_bno055_offsets_t offsets;
  bool restored = false;

  if (!FORCE_RECALIBRATE && prefs.getBytesLength("offsets") == sizeof(offsets)) {
    prefs.getBytes("offsets", &offsets, sizeof(offsets));
    bno.setSensorOffsets(offsets);
    restored = true;
    Serial.println("INFO: Restored saved calibration. Hold still, then wiggle slightly.");
  } else {
    Serial.println("INFO: No saved calibration. Gyro: hold still. Accel: hold in 6 orientations. Mag: figure-8.");
  }

  uint8_t sys, gyro, accel, mag;
  uint32_t start = millis();
  while (true) {
    bno.getCalibration(&sys, &gyro, &accel, &mag);
    Serial.printf("cal sys=%d gyro=%d accel=%d mag=%d\n", sys, gyro, accel, mag);
    if (bno.isFullyCalibrated()) break;
    if (restored && millis() - start > 15000) {
      Serial.println("WARN: not fully calibrated after restore, continuing anyway");
      break;
    }
    delay(500);
  }

  if (!restored && bno.getSensorOffsets(offsets)) {
    prefs.putBytes("offsets", &offsets, sizeof(offsets));
    Serial.println("INFO: Calibration saved.");
  }

  /* Initialize BLE system. */
  NimBLEDevice::init("ESP32_Ori_Sensor");
  server = NimBLEDevice::createServer();
  server->setCallbacks(new ServerCallbacks());

  NimBLEService *service = server->createService(SERVICE_UUID);

  characteristic = service->createCharacteristic(
      CHARACTERISTIC_UUID,
      NIMBLE_PROPERTY::READ |
          NIMBLE_PROPERTY::NOTIFY);

  characteristic->setValue("waiting");
  service->start();

  /* Start advertising. */
  NimBLEAdvertising *advertising = NimBLEDevice::getAdvertising();
  advertising->addServiceUUID(SERVICE_UUID);
  advertising->setName("ESP32_Ori_Sensor_Shoulder");
  advertising->start();
  Serial.println("INFO: BLE advertising started.");
}

// Data structure of our packet -> array for our quaternion data (4 long)
// Then the time stamp in miliseconds
struct __attribute__((packed)) Packet {
  int16_t q[4];
  uint32_t t_ms;
};

// LATER in packet add calibration-status byte to the packet (13 bytes total) 
// so the Python side can warn us live if a sensor’s mag isn’t at 3 (not calibrated). 
// Then we'd be able to catch yaw-sync problems without having to plug in each arduino and watch serial.
void loop()
{
  // calculate time
  static uint32_t next_ms = 0;
  uint32_t now = millis();
  if ((int32_t)(now - next_ms) < 0) return;
  next_ms += SAMPLE_MS;                                   // fixed rate, no drift
  if ((int32_t)(now - next_ms) > 0) next_ms = now + SAMPLE_MS;  // fell behind, resync

  if (!device_connected) return;

  // Send data in binary fitting in 8 bytes so we don't truncate our data
  // (BLE limit is 20 bytes and 4 sets of %.2f is 19-24 bytes (could truncate))
  // now variable is the time
  // 12-byte binary packet: 4 x int16 quaternion + uint32 timestamp (fits the 20-byte BLE limit)
  imu::Quaternion quat = bno.getQuat();
  Packet p = {
    { (int16_t)(quat.w() * 16384), (int16_t)(quat.x() * 16384),
      (int16_t)(quat.y() * 16384), (int16_t)(quat.z() * 16384) },
    now
  };
  characteristic->setValue((uint8_t*)&p, sizeof(p));
  characteristic->notify();
}
