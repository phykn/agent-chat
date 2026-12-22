// SPDX-License-Identifier: Apache-2.0
// Adapted from github.com/rjohnt/muse-gadget-macos (see THIRD-PARTY.txt); changed: alternates what it advertises,
// no AppKit, fewer events. Shows this Mac to the Muse phone app over Bluetooth while the owner pairs them.
// The hub starts it; only Bluetooth packets pass through here, never a key.
import CoreBluetooth
import Foundation

func emit(_ message: [String: Any]) {
    guard let data = try? JSONSerialization.data(withJSONObject: message) else { return }
    FileHandle.standardOutput.write(data + Data([10]))
}

final class Peripheral: NSObject, CBPeripheralManagerDelegate {
    var manager: CBPeripheralManager!
    let localName: String
    let serviceID = CBUUID(string: "7fdd3d1c-38ea-46cf-8b46-314ecf5f240c")
    let rxID = CBUUID(string: "4d593029-28a2-4a6e-a1f0-3c2d5e8f9b01")
    let txID = CBUUID(string: "d75dc4ca-7b2b-4e9c-8f0a-1d2e3f4a5b6c")
    var tx: CBMutableCharacteristic!
    var central: CBCentral?
    var pending: [Data] = []
    var round = 0

    init(name: String) {
        localName = name
        super.init()
        manager = CBPeripheralManager(delegate: self, queue: .main)
    }

    func peripheralManagerDidUpdateState(_ peripheral: CBPeripheralManager) {
        round += 1
        // Bluetooth went off or came back: whoever was connected is gone.
        pending.removeAll()
        if central != nil {
            central = nil
            emit(["event": "disconnected"])
        }
        switch peripheral.state {
        case .poweredOn: break
        case .unauthorized: return emit(["event": "denied"])
        case .poweredOff, .unsupported: return emit(["event": "off"])
        default: return
        }
        emit(["event": "waiting"])
        let rx = CBMutableCharacteristic(type: rxID, properties: [.write, .writeWithoutResponse], value: nil, permissions: [.writeable])
        tx = CBMutableCharacteristic(type: txID, properties: [.notify, .read], value: nil, permissions: [.readable])
        let service = CBMutableService(type: serviceID, primary: true)
        service.characteristics = [rx, tx]
        peripheral.removeAllServices()
        peripheral.add(service)
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, didAdd service: CBService, error: Error?) {
        if error != nil { return emit(["event": "failed"]) }
        advertise(name: true, round)
    }

    // The Muse app wants both the name and the service, which do not fit in one advertisement on a Mac.
    func advertise(name: Bool, _ current: Int) {
        guard current == round else { return }
        manager.stopAdvertising()
        manager.startAdvertising(name ? [CBAdvertisementDataLocalNameKey: localName]
                                      : [CBAdvertisementDataServiceUUIDsKey: [serviceID]])
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { [weak self] in self?.advertise(name: !name, current) }
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, central: CBCentral, didSubscribeTo characteristic: CBCharacteristic) {
        // One phone at a time.
        guard self.central == nil || self.central?.identifier == central.identifier else { return }
        self.central = central
        emit(["event": "subscribed", "mtu": min(central.maximumUpdateValueLength, 160) + 3])
        drain()
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, central: CBCentral, didUnsubscribeFrom characteristic: CBCharacteristic) {
        guard self.central?.identifier == central.identifier else { return }
        self.central = nil
        pending.removeAll()
        emit(["event": "disconnected"])
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, didReceiveWrite requests: [CBATTRequest]) {
        for request in requests {
            guard central?.identifier == request.central.identifier else {
                peripheral.respond(to: request, withResult: .insufficientAuthorization); continue
            }
            guard request.characteristic.uuid == rxID, request.offset == 0, let value = request.value, value.count <= 512 else {
                peripheral.respond(to: request, withResult: .invalidAttributeValueLength); continue
            }
            emit(["event": "write", "data": value.base64EncodedString()])
            peripheral.respond(to: request, withResult: .success)
        }
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, didReceiveRead request: CBATTRequest) {
        request.value = Data()
        peripheral.respond(to: request, withResult: request.offset == 0 ? .success : .invalidOffset)
    }

    func peripheralManagerIsReady(toUpdateSubscribers peripheral: CBPeripheralManager) { drain() }

    func drain() {
        guard let central else { return }
        while let packet = pending.first, manager.updateValue(packet, for: tx, onSubscribedCentrals: [central]) {
            pending.removeFirst()
        }
    }

    func command(_ record: [String: Any]) {
        switch record["command"] as? String {
        case "notify":
            guard let text = record["data"] as? String, let data = Data(base64Encoded: text), data.count <= 160,
                  pending.count < 512 else { return }
            pending.append(data)
            drain()
        case "stop": exit(0)
        default: break
        }
    }
}

guard CommandLine.arguments.count == 2,
      CommandLine.arguments[1].range(of: "^MuseGadget[0-9A-F]{6}$", options: .regularExpression) != nil else { exit(2) }
let peripheral = Peripheral(name: CommandLine.arguments[1])
DispatchQueue.global().async {
    while let line = readLine() {
        guard let record = (try? JSONSerialization.jsonObject(with: Data(line.utf8))) as? [String: Any] else { continue }
        DispatchQueue.main.async { peripheral.command(record) }
    }
    // The hub is gone.
    exit(0)
}
dispatchMain()
