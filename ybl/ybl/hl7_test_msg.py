import socket

message = """
MSH|^~\\&|cobas pro||Host||20260619134914+0900||OUL^R22^OUL_R22|6975|P|2.5.1|||NE|AL||UNICODE UTF-8|||LAB-29^IHE
PID|||||^^^^^^U|||U
SPM|1|26C54337&BARCODE||SERPLAS^^99ROC|||||||P^^HL70369|||~~~~|||||||||||||
SAC|||26C54337^BARCODE|||||||50096|3||||||||||||||||||^1^:^1
OBR|1|""||10002^^99ROC|||||||
ORC|SC||||CM
OBX|1|NM|10002^10002^99ROC^^^IHELAW|1|13.9|U/mL^^99ROC||N^^HL70078|||F|||||mals~BATCH||e801^ROCHE~42A7-06^ROCHE~1^ROCHE|20260617053450||||||||||RSLT
OBX|2|CE|10002^10002^99ROC^^^IHELAW|1|^^99ROC|||N^^HL70078|||F|||||mals~BATCH||e801^ROCHE~42A7-06^ROCHE~1^ROCHE|20260617053450||||||||||RSLT
"""

hl7_payload = (
    "\x0b"
    + message.replace("\n", "\r")
    + "\x1c\x0d"
)

HOST = "localhost"
PORT = 56000

sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
sock.connect((HOST, PORT))

sock.sendall(hl7_payload.encode("utf-8"))

ack = sock.recv(4096)

print("ACK RECEIVED:")
print(
    ack.decode("utf-8", errors="ignore")
       .replace("\x0b", "")
       .replace("\x1c", "")
       .replace("\r", "\n")
)

sock.close()