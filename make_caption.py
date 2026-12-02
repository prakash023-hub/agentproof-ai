from PIL import Image,ImageDraw,ImageFont

caption = Image.new("RGB",(960,100),"#101820")
draw = ImageDraw.Draw(caption)
font = ImageFont.load_default(size=40)
draw.text(
    (480,50),
    "May cause dizziness",
    font = font,
    fill ='white',
    anchor ='mm',
)

caption.save("risk_caption.png")